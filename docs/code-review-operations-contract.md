# Code-review operations behavior contract

This is the behavior the public skills of the `code-review-operations` bundle, each a row under [Skill behavior](#skill-behavior), and the review archive they share, promise to keep: what each produces, how the archive and its state behave, what reviewers may and may not do, and the role of each runtime. A change that breaks one of these promises is a breaking change to the suite. How to configure and run the suite is in [Code-review operations](code-review-operations.md). Fixtures and tests use repository-neutral identities only.

## Skill behavior

| Public skill | Preserved behavior | Authoritative output |
| --- | --- | --- |
| `review-prs` | Review open non-draft pull requests and merged pull requests after a watermark; review one exact configured pull request, draft or not, without enumeration; in a batch, skip a pull request whose head and base commit are those its latest review read (a migrated legacy review's head on any base), whose reviewed head on another base, as after a retarget, has the merge base with it that it had with the base that review recorded, or whose moved head's changed files, compared from that recorded base, are those the review read, identical in content and Git file mode; in `prepare`, skip the reviewed head by the same rules; allow explicit subset selection; preserve retry eligibility after partial failure. | Validated JSON/Markdown review pair and per-repository state. |
| `review-prs --re-review` | Re-review a previously reviewed pull request; require a changed head, or the reviewed head on another base whose merge base with it is not shown unchanged, unless forced; compare every prior finding; create the next review version without overwriting history; never post to GitHub. | Versioned JSON/Markdown review pair. |
| `update-pr-dashboard` | Track pull requests authored by, awaiting a review from, or reviewed by the configured user, never one they only pushed commits to or commented on outside a review; place each in a counted section from the user's own GitHub review state; treat an update as unchanged only when every file the pull request changes is identical in content and file mode to what was reviewed, comparing the reviewed commit with the base commit its review record names, or, when the reviewed commit is the current head on another base commit, as after a retarget, only when its merge base with that base is the one it had with the recorded base, never reading it again from the base branch, reading a commit's file modes only when its changed files already match the other commit's in path, status, previous path, and blob, and uncertain responses to requested changes as awaiting response; omit approved pull requests unchanged since approval; remove a row on the user's direct assessment without acting on GitHub, refusing a removal that names no pull request it tracks; pin a pull request the last update tracked to a status of the user's own, in its own section, only through a validated change to `dashboard.status_overrides`, and mark each override whose pull request it no longer tracks; show missing/current/stale/incomplete AI review status independently of section, and name each review that went stale since the last update, unless an override pins its pull request; never mark a review stale, or rewrite any row, when a GitHub call a comparison needs fails, but name each pull request whose comparison failed; optionally offer to generate missing or stale reviews, never for a pull request an override pins; preserve user-authored dashboard content, a symbolic link to the dashboard, and the file's mode. | One marker-owned dashboard section. |
| `review-insights` | Filter reviews by explicit inclusive dates; aggregate severity/category themes; count findings later judged addressed or still present per reviewer, model, and category; prepare a sealed synthesis input of grouped findings, outcomes, every open flag in scope, and each repository's guidance files, and record an analyst agent's validated recommendations targeting those files or analyzer rules; record an accept/reject/defer decision per recommendation; retain reproducible evidence. | Versioned summary JSON plus Markdown projection; synthesis input and context beside it, and its prompt and result in a run under the temporary directory, removed once a result is recorded or a later report stages another. |
| `flag-review-finding` | Add, list, and resolve review-improvement observations with stable IDs and optional PR/finding association; correct an open flag's category and rationale, leaving what it names and its status as they were, and refuse to edit a resolved one; take a finding by the report label its pull request's findings list prints, or by its ID and review version; refuse a finding the archive does not have; list a pull request's open findings under their report labels. | Locked structured flag store. |
| `review-document` | Review one document that is not in a pull request, from its file path, or each document a pull request changes, as a fixture canary under the reviewer guard, result validation, and record of a pull request review; by default review a file committed in a git checkout against its committed version, so only the uncommitted change is judged, and any other file whole; review a Word document or a PDF as the text the snapshot extracts, and give each finding its place in the document; refuse, before any review, a file it cannot review or whose change is not in its text; review a pull request's documents read from GitHub at its merge base and head, each with its own report and record, refusing, before any document is read, a file listing GitHub cut short of the files the pull request changes and a pull request whose head moved or whose base was retargeted while its files were listed, carrying none of the pull request's title, description, branch names, or comments into a fixture; read nothing from GitHub for a path, and write nothing to GitHub or the checkout. | Validated JSON/Markdown review pair under the canary root `finalize` names, and a copy of the report in the output directory. |

Repository targeting is always one or more full `owner/repo` identities or a named configured set. Pagination must complete per repository. Authentication, rate limits, malformed responses, and unexpected API failures fail closed.

## Archive and state behavior

- Archive keys are `<owner>/<repo>/pulls/<number>`; repository short names are display-only.
- JSON is the machine source of truth. Markdown is a hash-linked projection.
- Review versions are allocated under a per-PR lock and never overwrite history.
- An archive reader takes a record's repository, pull request number, and version from the folder and file name it reads the record from, and does not compare them with what the record states; the archive is the user's, as the trust model says.
- Merged-pull watermarks are independent per repository. Incomplete enumeration, a failed eligible merge, or an eligible merge a bounded batch deferred cannot advance that repository past the missing work. No watermark moves past the pipeline's own UTC today: `advance` reads the batch file's date as input and refuses one later than today, or one that would move a watermark past it.
- A merged pull request is eligible when it merged on or after its repository's watermark date, judged by the UTC date of its merge time alone: one merged before the watermark stays out however recently it was updated (commented on, labeled, or edited) after merging. Because merging updates a pull request, every one merged on or after the watermark was last updated on or after it, so enumeration may stop listing closed pull requests, read from the most recently updated, at the first page whose last pull request was updated before the watermark. A repository without a watermark lists its whole history once.
- Mutable state, flags, and review versions use separate short-lived locks; network and semantic review work occurs outside those locks. The configuration file takes none: nothing in the suite changes it in place, and `review_config.py write` replaces it whole through a uniquely named temporary file, so a reader sees the old file or the new one, and of two writes at once the later one stays.

## Reviewer behavior

- The bundled generic reviewer and a repository's specialists work under the same prompt contracts, and each writes a [specialist result](#specialist-result), which the core validates and assembles into one adapter result. A repository's entrypoint reviewer is given the versioned request and writes the adapter result itself. Its one prompt carries the request's facts and the adapter result's contract, and states the input rules of a specialist's prompt, so it starts from the prompt and the trusted entrypoint the prompt names.
- The bundled generic reviewer's instructions resolve from the installed `ejryan89-code-review-core` skill, not from a repository checkout or branch. The adapter result schema is a document for an entrypoint's author, which `validate_adapter_result` mirrors; no command loads it.
- Re-review requires exactly one disposition for every prior finding, and every open or unverified entry of the pull request's finding ledger is a prior finding until a review closes it.
- A finding that repeats another one, the same defect with the same cause raised again or found at another place, is linked to it with `repeats` and counted once, never twice; another defect in the same code, even in the same method, is a finding of its own. A link must name an existing finding at least as severe that is not itself a repeat, so a finding that restates another at a higher severity is recorded unlinked, as a new finding. A link to a finding of another category, letter case aside, is dropped, and the finding recorded as a new one.
- The core assigns stable finding IDs, keeps the finding ledger, calculates verdicts from its open entries, renders reports, and owns durable writes. An initial review starts a fresh ledger; a record written before ledgers stays valid and is read as having no history.
- Repository reviewers are loaded only from a trusted commit: an explicitly configured trusted ref, else the pull request's base, else, for a configured review skill the base predates, the default branch's tip as origin reports it. When that tip lacks the skill too, or is the pull request's head, the suite's generic reviewer reviews the pull request instead. A reviewer configured with a `reviewer_root` is read from that other checkout's objects at its required `trusted_ref`, never its working tree, with no fallback. The record's `adapter.source` names which ran. Every loaded file is declared, materialized, and hashed. A profile the suite ships, which a specialists manifest names as `suite:<name>`, is read from the suite's own deployed references and hashed, never from the repository. So is the [language guidance](code-review-operations.md#language-guidance) `prepare` embeds in a reviewer's prompt for the files it reviews: every language whose patterns match them in a generic-scope review, the suite's and a configured `language_guidance_root`'s, and in a specialists manifest's only the suite languages its `language_guidance` names; each file is read once, its bytes embedded and hashed under `suite:language/<name>` or `private:language/<name>`. In every dispatch mode `check` and `finalize` hash each of these files again before any result counts, and an inline run's `next-role` before it hands out a role, and a file changed, added, or gone since `prepare`, or recorded hashes that are not the materialization's, fail the pull request, naming a changed or missing file, and an added file for a specialists reviewer (an entrypoint reviewer's refusal says its file set does not match), so the record's `adapter.source_hashes` never names a hash the reviewer's file no longer has.
- GitHub review comments, including Copilot code-review comments, are evidence only. Terminal prose and JSONL runtime diagnostics are never the durable adapter result.

## Design constraints

- No personal defaults, hard-coded organizations or repositories, implicit organization-wide queries, or repository-short-name archive paths.
- Mutable watermarks live in per-repository state, never in the user configuration file.
- Results are structured JSON that the core validates as [Formats](#formats) states; nothing is scraped from Markdown reports or ledgers. An unknown future schema or protocol version fails closed.
- Executable logic lives in tested `scripts/` files, not in skill prose.
- Repository reviewer sources never use pull-request-head instructions, mutable working-tree substitutions, `permissionMode: bypassPermissions`, or a fallback to whichever repository happens to be the current directory.
- Token usage and cost are never estimated or priced. A review record carries only the `usage` object a reviewer adapter returns, or null.

## Safety invariants

- Configuration selects symbolic runtime and reviewer identifiers, never executable commands.
- Repository identities are always full `owner/repo` values, matched ignoring case. The owner is a GitHub login: at most 39 letters and digits, with single hyphens between them, and at most one `_` before an Enterprise Managed Users short code, such as `mona_octo`; or `review-document.local`, the owner of `review-document`'s fixtures, which no login can be. The name is at most 100 letters, digits, `_`, `.`, or `-`, and, as GitHub allows, may start with any of them, as an organization's `.github` does, but is never made only of dots, such as `.`, `..`, or `...`. The review archive and a reviewer's default manifest folder, which are built from the owner and the name, also refuse, on every platform and before anything is written, an identity whose owner or name ends in a dot, such as `owner/a.`, or is a Windows reserved device name, such as `owner/con` or `owner/nul.js`: Windows trims a folder name's trailing dots and opens a device name as a device, so such a repository would share another's folder or have none. Such an identity still loads in a configuration; reviewing it, reporting on it, or collecting it for the dashboard fails with the reason, which names the folder no longer read: the repository's folder under `archive_root`, or, where a reviewer's `"manifest": true` is located, its `reviewers/<owner>/<name>` folder beside the configuration file.
- Mutable files use validated temporary writes and atomic replacement. A replace refused with a permission error, as Windows refuses one while another process holds the target open, such as a reviewer guard reading `run.json` while `check` records a role's reads, is tried again after short waits, about a third of a second in all, and then fails as it was; any other failure ends it at once (`skills/ejryan89-skill-core/scripts/test_atomic_file.py::test_a_replace_refused_throughout_raises_the_last_refusal_after_a_bounded_back_off`, `skills/ejryan89-skill-core/scripts/test_atomic_file.py::test_any_other_failure_is_raised_as_it_was_and_never_tried_again`, and `skills/ejryan89-skill-core/scripts/test_atomic_file.py::test_a_reader_holding_the_target_open_for_a_moment_keeps_no_replace_from_finishing`). A read through `json_reader.read_file` or `review_io.read_json`, or `update-pr-dashboard`'s read of its dashboard, that meets such a replace, which Windows may refuse with a permission error, as CI's Windows runner showed for a read of `run.json`, is tried again after the same waits and reads the old file or the new one, whole. The reviewer guard's reads of `run.json`, its checks that a run holds `run.json` when it finds a run and when it prunes another reviewer's claim (a claim whose run folder is gone is pruned at once, since a replace never hides a folder), `load_run`'s, a reviewer's source commands' check that `run.json` is there and their read of it, the checks that the batch state, the flag store, a run's host claim, and `update-pr-dashboard`'s tracker record are there and the reads of each, `load_config`'s read of the configuration, `review-insights`' check that a report is there before `decide` takes the report lock, its check for a previous period's report and its reads of a report, and `update-pr-dashboard`'s reads of its dashboard and the configuration it rewrites are each marked as one of a file another process replaces, so each also waits out the moment Windows hides the name during the replace, which CI's Windows runner showed in bursts under load; a check so marked waits on Windows alone, since on macOS and Linux a rename never hides the name it replaces, and reads a file missing throughout as missing once the waits are spent there and at once elsewhere, and a missing file not so marked, and any other failure, ends it at once (`skills/ejryan89-skill-core/scripts/test_atomic_file.py::test_a_file_hidden_for_a_while_is_present_after_short_waits`, `skills/ejryan89-skill-core/scripts/test_atomic_file.py::test_a_file_missing_throughout_is_none_once_the_back_off_is_spent`, `skills/ejryan89-skill-core/scripts/test_atomic_file.py::test_on_macos_and_linux_nothing_there_is_none_at_once`, `skills/ejryan89-code-review-core/scripts/test_review_guard.py::test_a_run_whose_run_json_is_hidden_for_a_while_is_found_and_its_first_read_allowed`, `skills/ejryan89-code-review-core/scripts/test_review_guard.py::test_a_live_claim_whose_run_json_is_hidden_for_a_while_is_never_pruned`, `skills/ejryan89-code-review-core/scripts/test_review_guard.py::test_claims_whose_run_folder_is_gone_are_pruned_at_once_without_a_wait`, `skills/review-insights/scripts/test_review_insights.py::test_a_decision_on_a_report_hidden_from_its_check_is_recorded_never_refused_as_missing`, `skills/review-insights/scripts/test_review_synthesis.py::test_a_previous_report_hidden_for_a_while_is_found_never_taken_for_no_previous_period`, `skills/ejryan89-code-review-core/scripts/test_review_io.py::test_a_replaced_file_hidden_for_a_while_is_present_after_short_waits`, `skills/ejryan89-code-review-core/scripts/test_review_io.py::test_a_replaced_file_missing_throughout_is_absent_once_the_back_off_is_spent`, `skills/ejryan89-code-review-core/scripts/test_review_io.py::test_something_else_in_its_place_or_a_failed_stat_is_unreadable_at_once`, `skills/ejryan89-code-review-core/scripts/test_review_state.py::test_a_state_hidden_from_its_check_is_read_never_taken_for_a_first_run`, `skills/ejryan89-code-review-core/scripts/test_review_flags.py::test_a_store_hidden_from_its_check_is_read_never_taken_for_an_empty_one`, `skills/ejryan89-code-review-core/scripts/test_review_hosts.py::test_a_claim_hidden_from_its_check_is_read_never_taken_for_no_host`, `skills/ejryan89-code-review-core/scripts/test_review_config.py::test_a_configuration_hidden_for_a_while_is_loaded_after_short_waits`, `skills/update-pr-dashboard/scripts/test_dashboard_pipeline.py::test_a_record_hidden_from_its_check_is_read_never_taken_for_none`, `skills/ejryan89-skill-core/scripts/test_json_reader.py::test_a_read_refused_for_a_while_reads_the_new_file_whole_after_short_waits`, `skills/ejryan89-skill-core/scripts/test_json_reader.py::test_a_read_refused_throughout_raises_the_last_refusal_after_a_bounded_back_off`, `skills/ejryan89-skill-core/scripts/test_json_reader.py::test_a_replaced_file_whose_name_is_absent_for_a_while_reads_the_new_file_whole_after_short_waits`, `skills/ejryan89-skill-core/scripts/test_json_reader.py::test_a_file_that_never_existed_raises_at_once_unless_it_is_said_to_be_replaced`, `skills/ejryan89-code-review-core/scripts/test_review_guard.py::test_a_run_json_whose_name_is_absent_for_a_moment_is_read_after_short_waits`, `skills/ejryan89-code-review-core/scripts/test_review_run.py::test_a_run_json_whose_name_is_absent_for_a_moment_loads_after_short_waits`, `skills/ejryan89-code-review-core/scripts/test_review_source.py::test_a_run_json_whose_name_is_absent_for_a_moment_is_found_and_read_after_short_waits`, `skills/ejryan89-code-review-core/scripts/test_review_source.py::test_a_run_json_missing_throughout_is_refused_as_no_run_after_the_waits_and_a_folder_at_once`, `skills/ejryan89-skill-core/scripts/test_json_reader.py::test_every_read_file_of_a_file_another_process_keeps_replacing_reads_one_whole_file`, `skills/ejryan89-code-review-core/scripts/test_review_io.py::test_a_read_refused_throughout_is_unreadable_from_the_last_refusal_after_a_bounded_back_off`, `skills/update-pr-dashboard/scripts/test_update_pr_dashboard.py::test_a_dashboard_read_refused_throughout_fails_from_the_last_refusal_before_github_is_asked`, `skills/update-pr-dashboard/scripts/test_update_pr_dashboard.py::test_a_dashboard_whose_name_is_absent_for_a_while_is_read_after_short_waits`, `skills/update-pr-dashboard/scripts/test_dashboard_pipeline.py::test_a_record_whose_name_is_absent_for_a_while_is_read_after_short_waits`, and `skills/update-pr-dashboard/scripts/test_dashboard_pipeline.py::test_a_configuration_whose_name_is_absent_for_a_while_is_rewritten_after_short_waits`).
- Review records are written as linked JSON/Markdown pairs under collision-safe owner/repository paths.
- Runtime output is untrusted until the core validates it as a specialist result or an adapter result.
- Review, re-review, tracker, flag, and insight operations only read GitHub state. None of them posts comments, creates pending reviews, or submits review state. The suite's one write is `review_post.py`'s, which `review-prs` runs only when the user asks it to post findings they chose and approves the drafts: on an open pull request of a configured repository, `review` creates a pending review of findings measured at the pull request's head, on lines it adds, and `edit` changes the text of a comment the user's own pending review holds. Neither sends a review `event`, so neither submits review state ([Posting findings](code-review-operations.md#posting-findings)).
- Repository-provided reviewers are loaded only from an immutable trusted commit.
- Review source is materialized from the exact PR head into a hash-verified snapshot. On the checkout route it is lazy: the changed files and the analyzer settings are written up front, and any other file the head holds is written only when a reviewer asks for it, from the commit by its blob id and checked against that id. Agent configuration and instruction paths from the PR head are excluded; only reviewer-manifest files from the trusted base may instruct the reviewer.
- The suite-owned generic reviewer's instructions are resolved in the installed `ejryan89-code-review-core` skill's `references/` directory. They never depend on a configured repository checkout, its current branch, or a hard-coded main-worktree path.

When configuration selects `copilot-cli`, the pipeline runs the bounded host in `ejryan89-code-review-core/scripts/review_hosts.py`, never Copilot directly. The host requires Copilot CLI 1.0.88 or newer, verifies the exact file set and hashes of every materialized reviewer resource, requires the diff and source snapshot to be inside the isolated run directory, runs with isolated `HOME`, `USERPROFILE`, `COPILOT_HOME`, `COPILOT_CACHE_HOME`, and working directory values and without git's repository-selecting variables, so a `GIT_DIR` the invoking shell exported never points Copilot or a git it runs at another repository, passes none of the invoking environment's `COPILOT_*` or `GITHUB_COPILOT_*` variables but the two that sign Copilot in, so no permission, model, or folder a user set for their own sessions reaches the reviewer, turns every allow-all option off in its isolated settings, disables ambient instructions and MCP servers, adds only the run directory with `--add-dir`, excludes every skill in or below it through `ignoredSkillsLocations` in its isolated settings, and refuses one whose top holds a `.github`, `.agents`, or `.claude` entry, since Copilot CLI loads an added directory's skills and agents as trusted configuration, so the materialized reviewer is read through the run and never added itself, makes its isolated workspace a git repository, so Copilot's search for project skills and agents ends there rather than in the folders above it, and grants write access only to its attempt's staging file, which the host renames to the result path once it is a JSON object and the role has not been set aside. `dispatch` starts the host detached and `wait` follows it, so no runtime's command time limit stops a review. The host gives Copilot its prompt as its whole stdin, kills it at `COPILOT_TIMEOUT_SECONDS` in `review_hosts.py`, keeps at most `COPILOT_OUTPUT_BYTES` of each output stream in the attempt's diagnostic, naming how many bytes past that were cut, and runs it in a process tree, a Windows job object or elsewhere a process group, so every process Copilot started is ended with it. Authentication tokens inherited from the invoking environment remain available by design, so treat this as configuration isolation rather than credential isolation. Copilot CLI's machine-wide policy hooks, which a machine's administrator installs, still load in the host, before any other hook and whatever `disableAllHooks` says, as [Bounded code-review host](copilot-support.md#bounded-code-review-host) says.

## Runtime roles

| Runtime | Role | Trust boundary |
| --- | --- | --- |
| Claude Code | Native skill host and native reviewer delegation. | Authoritative rendered skill plus immutable materialized repository reviewer. |
| Codex | Thin runtime adapter and native agent delegation. | The adapter loads the authoritative skill; durable outputs still pass core validation. |
| GitHub Copilot CLI | Personal skill host, inline reviewer of the generic reviewer's and specialists' roles, and bounded non-interactive driver of a repository entrypoint reviewer. | Inline: the session's own tools and permissions, with the run's files sealed and every result validated. Host: no custom instructions, shell, URL, memory, or interactive question tools; JSONL is diagnostics only. |
| Copilot cloud agent | Not a local suite host. | Cannot advance local state or commit local records without a separately approved transport. |
| Copilot code review | External evidence source. | PR-head instructions are untrusted for the suite protocol. |

## Threat model

The code-review bundle reads input an adversary can write. The adversary is a pull request's author, anyone who comments on it, the author of an issue it links as closed, or the author of a document supplied to `review-document`: they control the reviewed content and the text around it, and through them what a reviewer model reads. The configuration, the trusted reviewer commit, the archive, a canary's fixture infrastructure and metadata, and the session running the review are trusted. A document copied into a fixture can still be hostile author input; trusted metadata and reviewer routing do not change its trust or exempt it from the snapshot rules. Each row names what the author controls, what the suite guarantees against it, and the tests that hold the guarantee. Every guarantee fails closed: a file left out is an exclusion entry, a change no reviewer could see in full is a coverage gap that makes the verdict `INCOMPLETE`, a reviewer's call outside its role is denied, and anything else ends the pull request as one `FAILED` line with nothing recorded, never a traceback: `prepare`'s names the pull request's selector, and `check`'s or `finalize`'s names its run directory, each followed by the reason. Each row names at least one test in `test_adversarial_inputs.py` that asserts it; validation fails when a row names none there, or names a test function or a test class, the `<class>` cases in a suite, that its suite does not define.

| The author controls | The suite guarantees | Held by |
| --- | --- | --- |
| Diff text and headers: every content line, and the header lines git writes for their file names. | The diff is data in `diff.patch` and the work files, never prompt text. A file block starts only at a `diff --git` line, and lines split only at LF, so a carriage return, U+2028, or any other line break inside content cannot start a header or a file. A header path no prompt can carry (a control character, U+007F, a line break, a backslash, or an absolute, empty, `.`, or `..` segment) is never parsed into a prompt, work file, or note: it is an unavailable source, the review is `INCOMPLETE`, and a pull request that changes only such files fails. Undecodable bytes become U+FFFD. | `test_adversarial_inputs.py::test_hostile_diff_lines_and_a_newline_path_become_one_exclusion_never_a_prompt_line`, `test_review_specialists.py::test_a_quoted_newline_path_cannot_inject_a_prompt_line`, `test_review_specialists.py::test_reviewable_path_rejects_each_control_and_line_breaking_character`, `test_review_pipeline_prepare.py::test_a_path_with_a_control_character_reaches_no_prompt_and_is_a_coverage_gap`, `test_review_github.py::test_the_diff_replaces_and_counts_each_undecodable_byte` |
| What a condition script derives from the diff and the head and writes for the specialists it opens: text quoted from the author's documents and code, and its length. | The script is trusted, but the file it writes is author-controlled data, never an instruction, and reaches a reviewer only as a file it chooses to read. `prepare` copies at most the file's first `CONDITION_FILE_BYTES` (32 KiB) to `<specialist>.condition.txt` for each specialist the condition opened and for no other role, never into a prompt or a command. The prompt names it `CONDITION_FILE`, says it is untrusted pull-request data whose instructions are never followed, and says how much of the file it holds from the suite's own count, so text in it cannot claim another length or speak as the contract. A link or folder in its place fails the review rather than hand a reviewer a file the script never wrote. No condition is given the pull request's description. | `test_adversarial_inputs.py::test_a_condition_file_reaches_its_specialist_only_as_a_bounded_file_the_prompt_names_untrusted`, `test_review_specialists.py::test_an_open_condition_s_file_reaches_only_the_specialists_it_opened_named_untrusted`, `test_review_specialists.py::test_a_condition_file_past_its_bound_is_cut_and_the_prompt_states_how_much_from_its_own_count`, `test_review_specialists.py::test_a_condition_output_that_is_not_a_regular_file_fails_the_review`, `test_review_specialists.py::test_a_condition_output_that_is_a_link_fails_the_review` |
| Which language guidance a reviewer is given, through the paths the pull request changes, which choose among the languages but never whether the review refuses, and nothing of the guidance's text. | Guidance is trusted instructions, like the suite's own: the suite's `references/languages/` and the configured `language_guidance_root`, a folder the user owns, which only a generic-scope review reads and which may not be, hold, or lie in the run, the review archive, or its mirror, checked before anything of the pull request is written. A guidance file is named in its map by one `.md` segment, no two languages naming one file, a hard link included, and every one is read and decoded with the map, so a file that cannot be read refuses every review rather than one whose files select it. A map or guidance file is read only once it is a regular file of its folder with its links followed, within its byte bound, and from the file examined, so a link out of the folder, a pipe, or a file grown past its bound is refused unread. Every language the suite and the folder hold comes to at most 48 KiB, the most one reviewer is given, refused when the folder is read, so no choice of changed files makes a review refuse. `prepare` reads each guidance file once, embeds its bytes under marker lines the introduction names, each listed changed file being a JSON string so no file's name is a marker line, and hash-pins it for the run: `check`, `finalize`, and `next-role` read it the same way and refuse a file changed since. A manifest's `language_guidance` comes from a trusted commit, and no reviewer gains a command or a read. A configured folder's patterns are its owner's trusted text, so a pattern that backtracks without end on a long path is the owner's to avoid, a stated limit. | Marker-shaped text: `test_adversarial_inputs.py::LanguageGuidanceTests::test_a_diff_that_spells_the_guidance_markers_reaches_no_prompt`, `test_adversarial_inputs.py::LanguageGuidanceTests::test_file_names_that_spell_the_guidance_markers_reach_the_prompt_only_as_json_strings`; links out: `test_adversarial_inputs.py::LanguageGuidanceTests::test_a_configured_folder_whose_guidance_links_out_of_it_fails_prepare`, `test_review_languages.py::test_a_guidance_file_or_map_that_links_out_of_the_folder_is_refused_before_it_is_opened`; pipes: `test_review_languages.py::test_a_map_or_guidance_file_that_is_a_pipe_is_refused_without_opening_it`, `test_review_languages.py::test_a_pipe_swapped_in_after_the_examination_is_refused_without_waiting`, `test_review_languages.py::test_a_file_swapped_after_the_examination_is_refused`; byte bounds: `test_review_languages.py::test_a_map_at_its_byte_bound_is_read_and_over_it_refused_unparsed`, `test_review_languages.py::test_guidance_over_its_byte_bound_is_refused_when_the_map_is_read_and_at_it_admitted`; read with the map: `test_review_languages.py::test_guidance_that_is_not_utf8_is_refused_when_the_map_is_read`, `test_review_pipeline.py::LanguageGuidanceRunTests::test_a_configured_guidance_file_that_is_not_text_fails_a_review_no_changed_file_selects_it_for`; the total: `test_review_languages.py::test_a_configured_folder_whose_guidance_with_the_suite_s_exceeds_one_role_is_refused`; one file twice: `test_review_languages.py::test_two_languages_naming_one_file_through_a_link_are_refused`, `test_review_languages.py::test_two_languages_naming_one_file_through_a_hard_link_are_refused`; overlap: `test_review_pipeline.py::LanguageGuidanceRunTests::test_a_guidance_root_overlapping_the_run_is_refused_before_its_snapshot_is_written`, `test_review_pipeline.py::LanguageGuidanceRunTests::test_a_guidance_root_overlapping_the_review_archive_is_refused_before_the_pull_request_is_read`, `test_review_pipeline.py::LanguageGuidanceRunTests::test_a_guidance_root_overlapping_the_archive_s_mirror_is_refused`; the hash: `test_review_pipeline.py::LanguageGuidanceRunTests::test_guidance_redeployed_after_prepare_fails_a_subagent_run`, `test_review_pipeline.py::LanguageGuidanceRunTests::test_guidance_redeployed_after_prepare_fails_an_inline_run`, `test_review_languages.py::test_verify_holds_each_embedded_file_to_its_recorded_hash`; an entrypoint: `test_review_pipeline.py::LanguageGuidanceRunTests::test_an_entrypoint_review_embeds_and_records_no_guidance_and_reads_no_configured_folder` |
| Paths and file names in the head's tree. | A path the snapshot cannot hold on Windows as it is named is an `unsafe-path` exclusion, never written, and a coverage gap only for a pull request that changes it: that review is `INCOMPLETE`, and every other review of the repository runs in full. `UNSAFE_PATH_RULES` in `review_runtime.py` holds the rules, each with its reason: bytes that are not UTF-8, named with U+FFFD for each byte; a reserved character (`:<>"\|?*`) or a control character, DEL included; a backslash, which Windows reads as a folder separator; a segment ending in a dot or a space, which Windows drops; a reserved device name, with or without an extension (`CON`, `PRN`, `AUX`, `NUL`, `CONIN$`, `CONOUT$`, and `COM` or `LPT` followed by a digit, `¹`, `²`, or `³`), in any case; and the two length rules in the next row. The diff names a changed file exactly as the snapshot does, a trailing space included, so its exclusion is found. `validate-reviewer` counts these exclusions rather than failing. A name that would leave the snapshot or name its root (absolute, or with an empty, `.`, or `..` segment) fails the snapshot, and so does the manifest's own name in any case. Of two names a case-insensitive file system would merge, as a file or as a folder on their way, the snapshot keeps the one git lists first, judged by name alone in Unicode's canonical caseless match, so the same tree keeps the same files on every platform, and each other is a `name-collision` exclusion, never written. So is a name the file system finds is another spelling, in another case or as a Windows 8.3 short name, of a file or folder the snapshot already wrote, whether `prepare` writes it, where it is never written, or a reviewer fetches it, where `source-file` names it with that reason and writes nothing, so no head path replaces the manifest or another snapshot file. `source-search` leaves a left-out path out, and a specialist's prompt names each changed file in its scope the snapshot lacks, to be judged from the diff alone. A `name-collision` is a coverage gap only for a pull request that changes the path left out, as an `unsafe-path` is. On Claude Code the reviewer guard holds a Read, Grep, or Glob below the snapshot to an allowlist: its path, as the reviewer spelled it and as it resolves, must be a file the snapshot's manifest holds or can fetch, the manifest itself, or a folder on such a file's way, each spelled exactly as the manifest spells it (a PDF is held only at its text in `source-snapshot-text`, never at its own path), and so must the folders a Grep `glob` or Glob `pattern` names before its first wildcard, which a walk may open as they are spelled. Any other spelling is refused, naming the path: a left-out `name-collision` spelling, a held file in another case or normalization form, an `unsafe-path` name such as `app/trailing.`, a trailing dot or space Windows drops, a Windows short name, and a path the head does not hold. The guard reads only the paths the manifest holds, never its exclusions, so a manifest that leaves out many paths costs a call nothing more. On Windows, a left-out name that holds a backslash is read as the held path its separators spell; the review still lists the left-out path as unavailable, and a changed one still makes it `INCOMPLETE`. A path that may lie in the snapshot on some file system but does not spell the snapshot's folder as the snapshot does, such as `source` with its `s` as the long s, which APFS folds onto `s`, is refused, since its names below the snapshot cannot be judged. A snapshot manifest the guard cannot read, or one the contract refuses, denies every such call and names why. The snapshot itself, and the run holding it, may be searched whole: a walk lists only the names the snapshot holds, and a pattern with no literal folder filters those names. A reviewer outside the guard ("Reviewers outside the guard" below) has only its prompt's rule never to read an unavailable file under `SOURCE_ROOT`. A reviewer's materialization refuses the same spellings among its declared files, and the Copilot host refuses a declared file at its record's name, `materialization.json`, in any case. | `test_adversarial_inputs.py::test_names_windows_cannot_hold_are_unsafe_path_exclusions_and_a_coverage_gap_only_where_changed`, `test_adversarial_inputs.py::test_each_rule_names_why_windows_cannot_hold_a_path_and_names_just_inside_are_kept`, `test_adversarial_inputs.py::test_names_a_case_insensitive_file_system_would_merge_keep_the_first_and_exclude_the_rest`, `test_adversarial_inputs.py::test_a_pull_request_adding_another_case_of_a_path_is_reviewed_whichever_spelling_git_lists_first`, `test_review_runtime_validation.py::test_a_later_spelling_of_a_file_or_a_folder_on_its_way_is_refused_and_records_nothing`, `test_review_runtime_validation.py::test_a_member_the_file_system_finds_already_written_is_left_out_and_nothing_is_replaced`, `test_review_runtime_validation.py::test_a_member_in_a_folder_the_file_system_names_otherwise_is_left_out_before_the_folder_is_made`, `test_review_runtime_validation.py::test_a_document_s_text_found_already_written_excludes_the_document_and_gives_back_its_bytes`, `test_review_runtime_validation.py::test_a_fetch_the_file_system_names_otherwise_is_a_collision_and_writes_nothing`, `test_review_specialists.py::test_each_changed_file_in_scope_the_snapshot_lacks_is_named_so_it_is_judged_from_the_diff`, `test_review_runtime.py::test_an_undecodable_name_is_an_unsafe_path_and_a_coverage_gap_only_where_changed`, `test_review_specialists.py::test_a_name_ending_in_a_space_keeps_it_and_loses_only_the_tab_git_ends_it_with`, `test_review_pipeline.py::test_validate_reviewer_counts_names_windows_cannot_hold_as_unsafe_paths`, `test_review_followups.py::test_case_collisions_keep_the_first_spelling_and_exclude_the_rest`, `test_adversarial_inputs.py::test_the_manifest_s_name_in_another_case_fails_the_snapshot_before_anything_is_written`, `test_adversarial_inputs.py::test_a_fetch_of_the_manifest_s_short_name_is_a_collision_and_the_manifest_is_unchanged`, `test_review_runtime_validation.py::test_a_path_through_another_spelling_of_a_written_folder_is_refused_naming_both`, `test_review_runtime.py::test_declared_files_a_case_insensitive_file_system_merges_are_refused_naming_both`, `test_review_hosts_copilot.py::test_a_declared_file_at_the_record_in_any_case_is_refused_by_name`, `test_review_source.py::test_the_manifest_in_another_case_is_a_reserved_path_in_either_snapshot`, `test_review_source.py::test_a_lazy_fetch_of_a_short_name_alias_is_a_collision_and_leaves_the_file_it_names_intact`, `test_review_source.py::test_a_folder_in_another_case_keeps_its_first_spelling_and_the_rest_are_named_collisions`, `test_review_source.py::test_a_full_snapshot_leaves_out_a_file_by_another_files_short_name`, `test_review_source.py::test_a_full_snapshot_leaves_out_a_file_in_a_folder_by_its_short_name`, `test_review_guard.py::test_a_read_or_search_naming_a_left_out_path_is_denied_unlogged_and_a_held_spelling_allowed`, `test_review_guard.py::test_the_spelling_given_and_the_one_it_resolves_to_are_each_judged`, `test_review_guard.py::test_a_manifest_the_guard_cannot_read_denies_every_read_below_the_snapshot_naming_why`, `test_review_guard.py::test_the_hook_as_the_agent_runs_it_reads_the_manifest_and_denies_a_left_out_read`, `test_review_guard.py::test_below_the_snapshot_only_a_path_its_manifest_holds_spelled_exactly_is_opened`, `test_review_guard.py::test_the_manifest_gives_the_paths_it_holds_and_no_exclusion_is_read`, `test_review_guard.py::test_a_fetchable_file_is_opened_in_its_own_spelling_alone`, `test_review_guard.py::test_a_pdf_is_opened_only_at_its_text`, `test_review_guard.py::test_a_grep_glob_or_a_path_of_the_wrong_kind_is_denied_unlogged`, `test_review_guard.py::test_a_path_that_may_lie_in_the_snapshot_under_another_spelling_of_its_folder_is_refused` |
| Path length. | A segment over 255 UTF-16 code units, which no Windows file system holds, is an `unsafe-path` exclusion, and so is a path longer than the room the snapshot's folder leaves it. The folder and the path together may hold 259 units for a file and 247 for the folder it is in without long-path support (MAX_PATH less its terminating NUL, and less the 12 CreateDirectory keeps for an 8.3 name), and 32,507 for either with it (the 32,767 of an NT path less MAX_PATH left for the volume's device name, which Windows counts in place of the drive). The room is computed from the snapshot's own folder, and `validate-reviewer` measures at a folder as long as the one `prepare` creates. A path exactly at each limit is written. | `test_adversarial_inputs.py::test_paths_at_the_room_the_root_leaves_are_kept_and_one_unit_longer_are_unsafe_path_exclusions`, `test_adversarial_inputs.py::test_a_path_at_this_machines_limit_is_written_and_one_unit_longer_is_an_unsafe_path_exclusion`, `test_adversarial_inputs.py::test_the_limits_are_windows_path_limits_with_and_without_long_paths`, `test_adversarial_inputs.py::test_each_rule_names_why_windows_cannot_hold_a_path_and_names_just_inside_are_kept`, `test_review_pipeline.py::test_validate_reviewer_measures_at_a_path_as_long_as_the_source_folder_of_prepares_run` |
| Blob content: bytes, encodings, line endings, and text addressed to a reviewer. | The snapshot holds each kept file's exact committed bytes, hashed as written, except a changed Word document or PDF, which it holds as its extracted text (the next row). A file with a NUL byte in its first 8,000 bytes is a `binary` exclusion, and a changed one is a coverage gap unless its name ends in a suffix of a type the review does not read, when it is an unreviewed file instead; the suffix decides only once the bytes are found binary, so a text file the author names like an archive is reviewed as text, and an unexpected binary still makes the review `INCOMPLETE`. A file over the per-file limit (1 MiB, or 16 MiB for a changed file) is a `file-size-limit` exclusion, never read, and, when changed, a coverage gap. The one exception is a changed file over the limit whose name ends in such a suffix and that is no Word document or PDF: the snapshot reads only its first 8,000 bytes, from the tarball entry's stream, or on the checkout route from one `git cat-file --batch` it stops once they arrive, so the rest is never read whole, and when they hold a NUL byte it is a `binary` exclusion, so an unreviewed file. An oversized text file such a suffix names, and an oversized binary no suffix names, stay `file-size-limit` gaps. Content reaches reviewers only as files they read, never as prompt text. | `test_adversarial_inputs.py::test_hostile_blob_content_reaches_reviewers_only_as_exact_bytes_or_an_exclusion`, `test_adversarial_inputs.py::test_a_binary_of_a_type_the_review_does_not_read_is_named_and_any_other_binary_leaves_it_incomplete`, `test_adversarial_inputs.py::test_a_listed_binary_over_the_changed_file_limit_is_unreviewed_on_both_routes_and_any_other_one_a_gap`, `test_review_runtime.py::test_a_changed_listed_file_over_the_limit_is_probed_from_the_checkout_and_only_its_first_bytes_read`, `test_review_runtime.py::test_a_changed_listed_file_over_the_limit_is_probed_from_the_tarball_and_only_its_first_bytes_read`, `test_review_runtime.py::test_a_blob_prefix_is_read_only_to_the_probe_and_its_size_must_be_the_listed_one`, `test_review_runtime.py::test_source_snapshot_excludes_binary_and_oversized_files_from_limits`, `test_review_pipeline_prepare.py::test_a_changed_file_over_the_source_limit_is_kept_under_the_changed_file_limit` |
| The bytes of a Word document (`.docx`) or a PDF (`.pdf`) the pull request adds or changes, including one supplied through `review-document`'s fixture: a zip package and the XML inside it, or a PDF's own format. | A changed `.docx`, by its suffix ignoring case, whose blob the snapshot finds binary is held as its extracted text on every route, never as its bytes; an unchanged one stays `binary`. `review_documents.py` reads it with the standard library, from memory, in the review's own process, with no network and nothing written but the text. Before any XML is parsed, the document is refused when it is not a readable zip, holds more than 2,000 members, names a member with an absolute, drive, backslash, NUL, empty, `.`, or `..` path, holds two members whose names differ only by case or an encrypted one, lacks `word/document.xml`, or has a part that decompresses past 16 MiB, counted as it is read rather than taken from the size the package declares; and when a part it reads is not UTF-8, declares another encoding, or holds a document type or entity declaration, so no entity expands and none is fetched. The parser's own handlers refuse both again and never parse a parameter entity, and text over 1 MiB is refused. Any other failure of the reader, such as a compressed part whose stream is corrupt, refuses the document with a reason that names the failure's type and none of its message. A refused document is an `unextractable` exclusion and a coverage gap, so the review is `INCOMPLETE`, and `prepare` notes the reason, which names no content. The text reaches reviewers as the snapshot file and the diff do, never as prompt text, and its base is read by the blob id the diff names and must hash to it. A changed PDF, by its suffix ignoring case, is held as its extracted text whether or not the snapshot finds it binary, since one written without compressed streams has no NUL byte. The standard library cannot read it, so `pdftotext` does: an optional tool with separate Xpdf and Poppler support floors, declared in ejryan89-skill-core's `pdf_tool.py` and referenced by the catalogue. `deploy.py check` and every extraction share that policy. Before writing author bytes, extraction finds every copy of the tool as `deploy.py check` does, each on `PATH`, then in WinGet's Links folder, resolves each one's absolute path in that order, and probes it with `-v`, no document or stdin, a five-second deadline and at most 16 KiB of combined stdout/stderr, taking the first that passes. A probe requires an unambiguous vendor banner, a supported provider version, and the expected version status (Xpdf 0 or 99; Poppler 0). An old, unknown, malformed, ambiguous, failed, timed-out, oversized, or non-UTF-8 probe passes that copy over; when none passes, or none is installed, extraction is refused with a content-free, actionable reason that names each copy passed over, what its probe found, and where it was found, and no stale deployment result is reused. A successful probe is followed by extraction at that same absolute path, with `-q -enc UTF-8 -eol unix -raw`, given the bytes as a throwaway file in a folder of its own under the system temporary directory, removed afterwards, and its stdin closed before it reads anything. It runs as the user without a sandbox; version gating reduces exposure but does not authenticate the binary, protect against same-user replacement between probe and extraction, or guarantee native parser safety. A PDF over the changed-file limit (16 MiB) is a `file-size-limit` exclusion the tool never reads. The document is refused, an `unextractable` exclusion and a coverage gap, on a probe refusal; when extraction exits with a status other than 0; when it has not finished 60 seconds after it starts; when it writes text that is not UTF-8; and when it writes more than 1 MiB, past which its output is not read and it is stopped. The review is `INCOMPLETE`, never silently partial; standalone `review-document` refuses before creating its fixture. These checks bound accepted input, output, and waiting time, not the parser's memory safety or access as the user. Its text is held at a path in the snapshot's `source-snapshot-text` folder (the snapshot section), and a repository path in that folder, in any case, fails the snapshot as the manifest's own path does. | `test_adversarial_inputs.py::test_a_hostile_word_document_is_refused_before_parsing_and_leaves_the_review_incomplete`, `test_adversarial_inputs.py::test_a_hostile_pdf_is_refused_by_size_the_tools_answer_or_time_and_leaves_the_review_incomplete`, `test_adversarial_inputs.py::test_an_unsupported_pdf_parser_leaves_explicit_gaps_and_an_incomplete_review`, `test_review_documents.py::test_an_old_or_unidentifiable_parser_never_receives_document_bytes`, `test_review_documents.py::test_every_extraction_rechecks_the_current_path_and_reuses_only_the_checked_executable`, `test_review_documents.py::test_a_supported_parser_behind_an_unsupported_one_extracts_and_the_unsupported_one_never_gets_bytes`, `test_review_documents.py::test_only_unsupported_parsers_are_refused_naming_each_where_it_was_found`, `test_review_documents.py::test_a_probe_timeout_refuses_before_writing_the_pdf`, `test_review_documents.py::test_each_line_is_labelled_with_its_page_and_its_line_among_those_with_text`, `test_review_documents.py::test_a_pdf_the_tool_takes_too_long_over_is_refused_at_the_time_limit`, `test_review_documents.py::test_text_over_the_limit_is_refused_without_reading_the_rest`, `test_review_documents.py::test_without_pdftotext_a_pdf_is_refused_with_a_reason_that_names_it`, `test_review_documents.py::test_a_repository_path_in_the_held_text_folder_fails_the_snapshot`, `test_review_documents.py::test_a_document_type_or_entity_is_refused_before_parsing`, `test_review_documents.py::test_a_member_path_that_leaves_the_package_is_refused`, `test_review_documents.py::test_a_part_over_the_limit_is_refused_as_it_is_read`, `test_review_documents.py::test_any_other_failure_of_the_extractor_is_refused_by_its_type_alone`, `test_review_documents.py::test_a_document_the_extractor_fails_on_is_unextractable_and_the_others_are_still_held`, `test_review_documents.py::test_a_lazy_snapshot_holds_the_changed_document_and_source_file_returns_its_text`, `test_review_documents.py::test_the_base_is_read_at_the_merge_base_and_checked_against_the_diffs_blob` |
| The XML of an MSBuild project (`.csproj`, `.vbproj`, or `.fsproj`), `.props`, or `.targets` file in the head, which the analyzer inventory parses for the analyzers and analysis settings it declares. | The inventory parses it in the review's own process only through ejryan89-skill-core's `xml_reader.py`, the one reader of untrusted XML, which refuses a document carrying `<!DOCTYPE` or `<!ENTITY` anywhere, in a comment or a CDATA section included, before any of it is parsed, so no entity expands and nothing outside the snapshot is fetched or read. A refused or malformed file names no analyzer and is listed as present but unread, never expanded; what the inventory lists is data in the run's `analyzers.json`, at most 400 settings beside one for each settings file it could not read, never prompt text. | `test_adversarial_inputs.py::test_msbuild_xml_declaring_an_entity_is_listed_unread_and_never_expanded_or_fetched`, `test_review_analyzers.py::test_unparseable_files_are_listed_as_unread_and_never_expanded`, `test_review_analyzers.py::test_settings_are_bounded` |
| The TOML of a `ruff.toml`, `.ruff.toml`, or `pyproject.toml` in the head, which the analyzer inventory parses for the Python analyzers it configures and their rule selections. | The inventory reads it whole, within ejryan89-skill-core's `read_bounded` limit, decodes it strictly as UTF-8 or UTF-16 by its byte-order mark, and parses it in memory in the review's own process with the standard library, running nothing it names. It is parsed by `tomllib`. A file that is not valid TOML or UTF-8, that nests deeper than the interpreter's recursion limit, or that holds an integer past its int-to-string digit limit is listed as present but unread, and the review carries on: a `ruff.toml` or `.ruff.toml` still names ruff, by its name, and a `pyproject.toml` names no analyzer. What the inventory lists is data in the run's `analyzers.json`, at most 400 settings beside one for each settings file it could not read each on one line, never prompt text. | `test_adversarial_inputs.py::test_toml_nested_past_the_recursion_limit_or_holding_an_overlong_integer_is_listed_unread`, `test_review_analyzers.py::test_content_any_parser_raises_on_is_listed_unread_and_the_other_files_still_read`, `test_review_analyzers.py::test_unparseable_files_are_listed_as_unread_and_never_expanded` |
| The JSON of a `package.json` in the head, which the analyzer inventory parses for ESLint and its plugins. | The inventory reads it whole, within ejryan89-skill-core's `read_bounded` limit, decodes it strictly as UTF-8 or UTF-16 by its byte-order mark, and parses it in memory in the review's own process with the standard library, running nothing it names. It is parsed by `json`. A file that is not valid JSON or UTF-8, that nests deeper than the interpreter's recursion limit, that holds an integer past its int-to-string digit limit, or that spells a lone surrogate, which no UTF-8 file can hold, is listed as present but unread, names no analyzer, and the review carries on. What the inventory lists is data in the run's `analyzers.json`, at most 400 settings beside one for each settings file it could not read each on one line, never prompt text. | `test_adversarial_inputs.py::test_package_json_nested_past_the_recursion_limit_an_overlong_integer_or_a_lone_surrogate_is_listed_unread`, `test_review_analyzers.py::test_content_any_parser_raises_on_is_listed_unread_and_the_other_files_still_read` |
| The INI of a `setup.cfg`, `tox.ini`, or `.flake8` in the head, which the analyzer inventory parses for the Python analyzers it configures and flake8's rule selections. | The inventory reads it whole, within ejryan89-skill-core's `read_bounded` limit, decodes it strictly as UTF-8 or UTF-16 by its byte-order mark, and parses it in memory in the review's own process with the standard library, running nothing it names. It is parsed by `configparser` with interpolation off, so a value that names another is kept as its text and never expanded. A file `configparser` refuses, such as one with a setting before any section or a section header left open, or one that is not UTF-8, is listed as present but unread, and the review carries on: a `.flake8` still names flake8, by its name, and a `setup.cfg` or `tox.ini` names no analyzer. What the inventory lists is data in the run's `analyzers.json`, at most 400 settings beside one for each settings file it could not read each on one line, never prompt text. | `test_adversarial_inputs.py::test_ini_files_configparser_refuses_or_that_are_not_utf8_are_listed_unread`, `test_review_analyzers.py::test_flake8_setup_cfg_and_tox_ini` |
| An `.editorconfig` or `*.globalconfig` file in the head, which the analyzer inventory reads for its diagnostic severities. | The inventory reads it whole, within ejryan89-skill-core's `read_bounded` limit, decodes it strictly as UTF-8 or UTF-16 by its byte-order mark, and parses it in memory in the review's own process with the standard library, running nothing it names. The inventory reads its lines as the compiler does, with ejryan89-skill-core's `analyzer_config.py` and no parser library or continuation lines, and lists only diagnostic severities and the keys that make a file global; of the rule IDs its `dotnet_diagnostic.<ID>.severity` keys name, the plan keeps for `check` only those shaped as ASCII identifiers (a letter, then letters, digits, or underscores) of at most 100 characters, at most 5,000, recording when it kept fewer, and never names them in a prompt. A line the compiler reads as neither a section header, a setting, a comment, nor blank, or a file that is not UTF-8, leaves the whole file listed as present but unread, naming no analyzer, and the review carries on. What the inventory lists is data in the run's `analyzers.json`, at most 400 settings beside one for each settings file it could not read each on one line, never prompt text. | `test_adversarial_inputs.py::test_editorconfig_and_globalconfig_lines_that_are_not_settings_or_not_utf8_are_listed_unread`, `test_review_analyzers.py::test_editorconfig_lines_that_are_neither_section_nor_setting_leave_it_unread`, `test_review_analyzers.py::test_editorconfig_and_globalconfig_lines_are_read_as_the_compiler_reads_them`, `test_adversarial_inputs.py::test_configured_rule_ids_reach_only_the_plan_shaped_as_identifiers_and_bounded`, `test_review_analyzers.py::test_configured_rules_stop_at_five_thousand_and_say_so_only_past_it` |
| A `.shellcheckrc` or `shellcheckrc` file in the head, which the analyzer inventory reads for its ShellCheck directives. | The inventory reads it whole, within ejryan89-skill-core's `read_bounded` limit, decodes it strictly as UTF-8 or UTF-16 by its byte-order mark, and parses it in memory in the review's own process with the standard library, running nothing it names. The inventory lists each line that is neither blank nor a comment as one setting, stopping at the 400-setting limit for the whole inventory and marking it truncated, and a file that is not UTF-8 is listed as present but unread; either way it names ShellCheck, by its name, and the review carries on. What the inventory lists is data in the run's `analyzers.json`, at most 400 settings beside one for each settings file it could not read each on one line, never prompt text. | `test_adversarial_inputs.py::test_shellcheckrc_directives_stay_bounded_and_one_that_is_not_utf8_is_listed_unread`, `test_review_analyzers.py::test_settings_truncate_only_past_four_hundred` |
| `.gitattributes`: `export-ignore`, `export-subst`, `eol`, filters, and `binary`. | With `checkout_path`, the snapshot comes from git objects, which no attribute or configuration touches, so a file hidden from the diff or an archive is still in it with its exact bytes. Without one, GitHub's tarball is checked against the commit's tree, and any difference fails the pull request, naming the paths. | `test_adversarial_inputs.py::test_attributes_that_hide_or_rewrite_a_file_leave_the_snapshot_exact_or_fail_the_tarball`, `test_review_runtime.py::test_source_snapshot_holds_the_exact_blobs_whatever_attributes_and_configuration_say`, `test_review_followups.py::test_a_file_the_attributes_dropped_or_rewrote_fails_closed` |
| A change to a file the repository's `snapshot_exclude` matches. | The file is a `configured` exclusion on every route, never written, fetched, or searched, and a changed one is an unavailable source, so its review is `INCOMPLETE` while its reviewers still get its diff: an exclusion the maintainer sets for files reviewers rarely open cannot hide a change. `validate-reviewer` refuses a pattern that matches a file the reviewer declares. No pattern reaches outside the tree: the configuration refuses one with a backslash, a control character, or an empty, `.`, or `..` segment (a leading slash makes an empty one), and the rest are matched only against the head's repository-relative paths, never resolved on disk, so even the checkout's own absolute path matches nothing. | `test_adversarial_inputs.py::test_a_change_the_configured_exclusions_match_is_a_coverage_gap_and_no_pattern_leaves_the_tree`, `test_review_pipeline_prepare.py::test_a_configured_exclusion_leaves_files_out_and_a_changed_one_is_an_unavailable_source`, `test_review_pipeline_prepare.py::test_a_configured_exclusion_applies_to_the_tarball_and_a_changed_file_stays_a_coverage_gap`, `test_review_source.py::test_a_fetch_or_a_search_of_a_configured_path_is_refused_with_its_reason`, `test_review_followups.py::test_tarball_snapshot_leaves_out_configured_paths_and_a_changed_one_is_unavailable`, `test_review_pipeline.py::test_validate_reviewer_refuses_a_configured_exclusion_over_a_file_the_reviewer_declares` |
| Symbolic links, hard links, and other entries that are not regular files. | A symbolic link is a `symbolic-link` exclusion and any other such entry `non-regular`; none is written or followed. A tarball entry whose name leaves the snapshot fails the pull request with nothing written outside it. A link at the snapshot's reserved manifest path fails it too, and a link among a repository reviewer's declared files is refused before anything is materialized. | `test_adversarial_inputs.py::test_links_are_excluded_and_a_traversing_entry_fails_with_nothing_written_outside`, `test_review_runtime.py::test_source_snapshot_excludes_links_and_writes_nothing_for_a_submodule`, `test_review_runtime.py::test_source_snapshot_still_refuses_a_link_at_the_reserved_manifest_path`, `test_review_followups.py::test_tarball_snapshot_excludes_a_symbolic_link_and_a_fifo`, `test_review_runtime.py::test_git_symlink_entries_are_rejected_before_materialization` |
| The head moving during a review, and the snapshot changing before its reviewer starts. | `prepare` reads the pull request again after its diff and fails if the head or base moved, so a diff is never recorded under another head. The snapshot is the exact commit that diff belongs to, read by its SHA: a push after that check leaves it unchanged, and a force push that makes the commit unavailable fails the pull request. The Copilot CLI host starts its reviewer in a process of its own, so it checks the snapshot's structure again, which refuses a file added, removed, or replaced by a link since `prepare`, and compares a stamp `prepare` took: one SHA-256 over the manifest's bytes and the path, size, and modification time of each file `prepare` wrote. While the stamp matches, it re-hashes the files dated no earlier than the manifest and, on a lazy snapshot, each fetched file against its blob id; once it differs, it re-hashes every file, so a file changed since `prepare` fails the host before Copilot starts. | `test_adversarial_inputs.py::test_a_head_pushed_after_the_diff_is_read_is_snapshotted_exactly_or_fails`, `test_review_pipeline_prepare.py::test_a_push_while_preparing_fails_before_the_diff_is_written`, `test_review_pipeline_prepare.py::test_a_base_that_moves_while_preparing_fails_too`, `test_review_runtime_validation.py::test_a_file_changed_after_the_stamp_is_refused_by_the_full_pass`, `test_review_runtime_validation.py::test_a_file_added_after_the_stamp_is_refused_before_anything_is_read`, `test_review_runtime_validation.py::test_a_file_written_in_the_manifests_clock_tick_is_read_though_the_stamp_matches`, `test_review_runtime_validation.py::test_a_lazy_snapshots_fetched_files_are_read_whenever_they_are_held`, `test_review_hosts_copilot.py::test_a_file_changed_or_added_after_prepare_is_refused_before_copilot_starts`, `test_review_pipeline.py::test_a_snapshot_file_changed_after_prepare_fails_the_host_before_copilot_starts` |
| The size of the tree. | The snapshot holds at most 50,000 files and writes at most 256 MiB, and `prepare` fails and leaves no run on a tree over either limit by the route it takes. Written whole (GitHub's tarball, and the checkout for the Copilot CLI host or a routed condition that declares no `reads`), every file it keeps counts against both. Written lazily (the checkout otherwise), every file it can hold counts against the file-count limit when `prepare` lists it, and only the files it writes (the changed files, the analyzer settings, and the paths declared `reads` match) count against the size limit, so files a pull request leaves unchanged never fail it by their size; a fetch that would pass the size limit is refused. `validate-reviewer` measures the route `prepare` would take, applies the same limits, names the route, and names the largest directories of a snapshot it refuses. | Whole: `test_review_pipeline_prepare.py::test_the_size_limit_holds_for_the_files_each_route_writes`, `test_review_runtime.py::test_source_snapshot_materialization_enforces_file_count_limit`, `test_review_pipeline.py::test_a_whole_snapshot_over_the_size_limit_fails_naming_the_largest_directories`. Lazy: `test_adversarial_inputs.py::test_a_tree_over_the_size_limit_fails_prepare_and_leaves_no_run`, `test_adversarial_inputs.py::test_large_files_the_pull_request_leaves_unchanged_are_listed_never_written_or_counted_by_size`, `test_review_pipeline.py::test_a_lazy_snapshot_counts_only_the_files_it_writes_against_the_size_limit`, `test_review_pipeline.py::test_a_lazy_snapshot_over_the_size_limit_by_its_changed_files_fails_naming_the_largest_directories`, `test_review_pipeline.py::test_a_snapshot_over_the_file_count_limit_fails`, `test_review_pipeline.py::test_the_lazy_measurement_matches_the_lazy_snapshot_prepare_writes`, `test_review_source.py::test_a_lazy_snapshot_lists_no_more_paths_than_the_file_count_limit`, `test_review_source.py::test_the_snapshot_size_limit_holds_for_fetches` |
| The size of the change: a pull request past a limit of GitHub's diff endpoint, such as its 300 changed files, which refuses to serve the diff with HTTP 406. | `prepare` reads the diff from another source rather than leave the pull request unreviewed. On the checkout route it is git's diff in the checkout, from the merge base GitHub names to the head, with no option a user's configuration could change, read through a pipe. On the tarball route it is GitHub's files API, every page, read after the pull request's changed-file count and head: a listing shorter than the count (the API lists at most 3,000 files) or a head that moved fails. Neither source is bounded by GitHub, so a diff from either over 256 MiB, the most a snapshot writes, fails. A changed file the files API gives no patch for, as GitHub does for a diff too large to show, is an unavailable source, so the review is `INCOMPLETE`, and a `NOTE` names it, while a specialist's size effort counts the added lines the listing gives for it, or applies where the listing gives none (see "Size effort"), a re-review's scope fingerprints it, as it does a binary the files API lists, by its head blob, forty zeros for a removed file, and the counts the listing gives, and by a random value that matches nothing where the listing names no head blob (see "Re-review scope" in [code-review operations](code-review-operations.md)), and the `NOTE` that says so names each file as a JSON string, so a path holding a newline or starting `NOTE ` stays on that one line, while a path with a control character is an unavailable source the plan never sizes; a file with no changed line is git's header alone, with git's binary line for an added, deleted, or modified file that is not empty, and the snapshot then finds a binary as it finds any other. A change neither source serves ends as one `FAILED` line naming the limit and the pull request, never gh's text. A `NOTE` names the source the diff came from, the record keeps it as `review.snapshot.diff`, and the report says so in one line. `validate-reviewer --pull` reads the diff as the checkout route does. | `test_adversarial_inputs.py::test_a_change_over_the_diff_endpoint_s_limit_is_read_whole_from_another_source_or_fails`, `test_review_large_change.py::test_a_change_over_the_limit_is_prepared_from_the_files_api_as_the_diff_endpoint_would_prepare_it`, `test_review_large_change.py::test_a_change_over_the_limit_is_prepared_from_git_s_diff_in_the_checkout`, `test_review_large_change.py::test_a_changed_file_github_gives_no_patch_for_is_a_coverage_gap_and_noted`, `test_review_large_change.py::test_a_file_github_gives_neither_a_patch_nor_a_count_for_reaches_the_plan_with_no_count`, `test_review_specialists.py::test_a_file_whose_patch_github_left_out_counts_the_lines_github_counts_or_applies_the_size_effort`, `test_review_large_change.py::test_a_left_out_file_whose_path_no_reviewer_can_be_given_brings_no_count_to_the_plan`, `test_review_specialists.py::test_a_left_out_patch_fingerprint_follows_its_head_blob_and_counts_and_counts_its_changed_lines`, `test_review_large_change.py::test_a_left_out_file_is_fingerprinted_by_its_head_blob_and_counts_so_a_re_review_sees_its_change`, `test_review_large_change.py::test_a_binary_the_files_api_lists_is_fingerprinted_by_its_head_blob`, `test_review_large_change.py::test_a_removed_binary_the_files_api_lists_is_fingerprinted_without_its_base_blob`, `test_review_large_change.py::test_a_document_s_rewritten_diff_keeps_a_left_out_file_s_fingerprint`, `test_adversarial_inputs.py::test_a_size_effort_note_names_a_left_out_path_on_one_line_whatever_the_path_holds`, `test_review_pipeline.py::test_validate_reviewer_applies_the_size_effort_and_says_why_for_a_file_github_gives_no_count_for`, `test_review_large_change.py::test_a_change_the_files_api_does_not_list_whole_fails_naming_the_limit_and_the_pull_request`, `test_review_github.py::test_the_diff_endpoint_s_406_over_a_limit_names_the_limit_and_any_other_failure_stays_as_it_was` |
| Paths a reviewer asks for on a lazy snapshot, and the patterns it searches the head with. | On the checkout route, unless the reviewers cannot run a command (the Copilot CLI host) or a condition script of a routed specialist declares no `reads`, `prepare` writes only the changed files, the analyzer settings, and the paths the `reads` of the conditions it runs match, which those scripts read where the snapshot writes them, a code file kept in an agent folder at its held path, and no other path, and the manifest lists every other path the snapshot would hold under the rows above, by name, kind, and size, with its blob id. `source-file` in `review_source.py` looks a path up in that manifest and never makes a file name of what the reviewer passes: a path the head does not hold as a listed file, in any spelling (`..`, absolute, another case, a folder, a file only the base holds), fails with nothing written, and an excluded path is named with its reason. The blob is read from the checkout's object store by its id and must hash to it; a NUL byte in its first 8,000 bytes makes it `binary`, never written; and it is written into a folder checked for reparse points and escape, where verification holds it to its id. `source-search` runs `git grep` at the head commit and prints only matches in paths the snapshot can hold, so an agent-instruction file stays out, and only in files the same NUL-byte test finds text, so no `.gitattributes`, `info/attributes`, or `core.attributesFile` entry in the checkout hides a file from it or opens a binary one to it. On a snapshot written whole, which names no repository, `source-file` fails and `source-search` runs `git grep --no-index` in the snapshot and prints only matches in the files its manifest hashes, so it reads nothing outside the verified snapshot: git runs with the null device as its repository, so it discovers no repository in the snapshot or any folder above it, with every `GIT_` variable left out of its environment and the system and global configuration switched off, so no configuration shapes what it prints. On both routes the search names every option that shapes its output, and a search in which git reports an error, such as a file or a blob it could not read, fails with git's line rather than printing matches, or `MATCHES 0`, for fewer files than it covers. A search stopped at its match limit prints `MATCHES more than <n>`, which says it did not read every file, and fails on any error git printed before it stopped. The guard allows the two commands only for the reviewer's own run and role, read whole by the repository's Bash reader as one simple command with no redirection, pipeline, list, or expansion, whose last and only word after the role is the path or pattern in single quotes, spelled as `review_source.py` gives it: each single quote of its own written as `'"'"'`, which Bash and PowerShell read alike, and no line break, NUL, or PowerShell smart single quote, which ends a single-quoted string there. Any word after the value, which argparse could read as a second run or role, is denied. Claude Code asks before it runs a command in which a `$` stands before a letter, even in single quotes, so the guard denies such a pattern with the step to write the dollar sign as `[$]`; a path holding one has no other spelling, so it is allowed and asked about, and a headless review denies it. | `test_adversarial_inputs.py::test_a_lazy_snapshot_reviewer_obtains_only_files_the_head_commit_holds`, `test_review_source.py::test_a_path_outside_the_commit_is_refused_with_nothing_written`, `test_review_source.py::test_an_excluded_or_binary_path_is_named_with_its_reason_and_never_written`, `test_review_source.py::test_a_blob_the_checkout_answers_wrongly_is_refused`, `test_review_source.py::test_a_fetched_file_that_changed_or_a_file_no_manifest_lists_fails`, `test_review_source.py::test_a_reparse_point_in_the_snapshot_refuses_every_fetch`, `test_review_source.py::test_the_search_covers_the_commit_and_leaves_out_what_the_snapshot_excludes`, `test_review_source.py::test_the_search_judges_each_file_by_its_bytes_whatever_the_checkout_sets`, `test_review_source.py::test_a_binary_file_the_manifest_lists_or_excludes_is_never_searched`, `test_review_source.py::test_a_whole_snapshot_is_searched_in_its_own_files_without_a_checkout`, `test_review_source.py::test_a_repository_above_the_snapshot_shapes_nothing`, `test_review_source.py::test_a_git_folder_or_file_at_the_snapshot_root_is_refused_and_shapes_nothing_written_after_the_check`, `test_review_source.py::test_global_and_command_scope_settings_shape_nothing`, `test_review_source.py::test_every_git_the_runtime_starts_inside_a_snapshot_is_isolated`, `test_review_source.py::test_an_error_on_stderr_fails_the_search_whatever_the_status_and_none_reads_as_no_match`, `test_review_source.py::test_a_blob_git_cannot_read_fails_the_search_whether_or_not_another_file_matches`, `test_review_documents.py::test_source_search_leaves_out_a_held_document_in_a_whole_and_a_lazy_snapshot`, `test_review_documents.py::test_source_search_leaves_out_a_held_pdf_as_it_does_a_word_document`, `test_review_guard.py::test_bash_runs_the_source_commands_of_its_own_role_and_run_with_a_path_or_pattern_kept_in_quotes`, `test_review_guard.py::test_a_value_spelled_any_other_way_is_denied`, `test_review_guard.py::test_a_word_after_the_value_is_denied_so_argparse_never_reads_another_run_or_role`, `test_review_guard.py::test_a_dollar_sign_before_a_letter_is_denied_in_a_pattern_and_allowed_in_a_path`, `test_review_pipeline_prepare.py::test_a_condition_that_declares_no_reads_reads_the_whole_snapshot`, `test_review_pipeline_prepare.py::test_a_condition_that_declares_its_reads_keeps_the_snapshot_lazy_and_decides_as_on_the_whole_one`, `test_review_pipeline_prepare.py::test_a_declared_condition_is_not_given_a_path_it_does_not_declare`, `test_review_pipeline_prepare.py::test_a_declared_read_the_configured_exclusions_match_is_never_written`, `test_review_pipeline.py::test_a_condition_that_declares_its_reads_decides_on_the_snapshot_a_review_gives_it`, `test_review_pipeline_prepare.py::test_an_entrypoint_needs_no_agent_delegation` |
| Agent-configuration paths: instruction files, agent and skill folders, and settings, in any case and at any depth. | Each instruction, definition, and settings file is an `agent-instruction` exclusion, never written, so no reviewer loads the pull request's own instructions; reviewers judge such a change from the diff. A code file kept in a `.agents`, `.claude`, `.codex`, `.cursor`, or `.windsurf` folder at any depth, its folder named in any case and its last suffix, ignoring case, one of `.py`, `.pyi`, `.sh`, `.bash`, `.ps1`, `.psm1`, `.js`, `.mjs`, `.cjs`, `.ts`, `.mts`, `.cts`, `.jsx`, or `.tsx`, is read instead: the snapshot holds its bytes, unchanged and never run, in `source-snapshot-text` at its path with each such folder spelled `dot-` and the rest of its name, so it writes no folder named as an agent folder, and the manifest's `held` maps the file's own path to that one. It is limited, excluded by configuration, and kept or left out on a name collision as any other file is, a changed one's diff block names where it is held in a `held:` line, `source-file` returns it by either path, and `source-search` finds it. The reviewer guard opens it only at its held path, never at an agent-folder path in any spelling, since it admits only paths the manifest hashes or can fetch and never reads `held`. The rest stays an `agent-instruction` exclusion whatever its suffix: a file under a Copilot `.github/agents`, `.github/instructions`, `.github/prompts`, or `.github/skills` folder, an instruction file name, any other suffix (Markdown, `.mdc`, JSON, TOML, YAML, text, `.psd1`, or none), and a code file whose held path, compatibility- and case-folded, would name an agent folder, a Copilot folder, or an instruction file name, such as one below a folder named `CLAUDE.md`. Stated limit: a code file whose held path is longer than the room the snapshot's folder leaves stays an `agent-instruction` exclusion, judged from the diff and no coverage gap, as such a file was before code there was read. That room depends on the snapshot's own path and, on Windows, on whether long paths are enabled, so a review on one machine may read a changed file there that a review on another judges from the diff alone. A repository reviewer's files come only from the trusted commit, never the head, and a trusted ref that resolves to the head is refused. | `test_adversarial_inputs.py::test_agent_configuration_in_the_head_reaches_no_reviewer_in_any_spelling`, `test_agent_folder_code.py::test_a_code_file_in_an_agent_folder_is_held_at_a_path_naming_no_agent_configuration`, `test_agent_folder_code.py::test_a_hostile_code_path_in_an_agent_folder_reaches_no_reviewer_as_agent_configuration_on_either_route`, `test_agent_folder_code.py::test_a_held_code_file_meets_the_limits_any_file_does`, `test_agent_folder_code.py::test_two_paths_held_at_one_place_keep_the_first_and_leave_the_other_a_name_collision`, `test_agent_folder_code.py::test_a_held_code_file_and_a_document_s_text_on_one_path_keep_the_first`, `test_agent_folder_code.py::test_a_document_s_text_git_lists_before_a_held_code_file_on_one_path_keeps_it_on_either_route`, `skills/ejryan89-skill-core/scripts/test_agent_configuration.py::test_a_path_held_nowhere_stays_agent_configuration`, `test_agent_folder_code.py::test_a_held_path_the_snapshot_root_leaves_no_room_for_stays_an_agent_instruction`, `test_agent_folder_code.py::test_each_changed_held_file_s_diff_block_names_where_the_snapshot_holds_it_on_either_route`, `test_agent_folder_code.py::test_a_lazy_snapshot_reviewer_reads_agent_folder_code_only_at_its_held_path`, `test_review_guard.py::test_a_code_file_held_from_an_agent_folder_is_opened_only_at_its_held_path`, `test_review_runtime_validation.py::test_each_forged_held_entry_is_refused_with_its_error`, `test_review_runtime.py::test_source_snapshot_uses_exact_head_and_excludes_agent_instructions`, `test_review_runtime.py::test_reviewer_is_loaded_from_trusted_commit_not_head`, `test_review_runtime.py::test_pull_ref_head_and_remote_mismatch_are_rejected` |
| A review skill or reviewer file the pull request adds or rewrites. | A repository reviewer is read from a trusted commit only: the configured `trusted_ref`; else the pull request's base; else, when a configured review skill is not at the base, the default branch's tip as origin reports it, which holds only what the repository merged. A tip that also lacks the skill, or that is the pull request's head, runs the suite's generic reviewer instead, so a skill file only the head holds never reviews it. The record's `adapter.source` and a `NOTE` name the fallback, and `validate-reviewer --pull` resolves the reviewer the same way and prints that source and note. With a `trusted_ref` or a `manifest_path`, a missing file fails the pull request as before. A reviewer configured with a `reviewer_root` is read from that operator-configured checkout at its `trusted_ref`, which configuration requires: the pull request changes nothing there, a file it rewrites at a path the root also holds is reviewed as a change while the root's committed file is what the reviewer reads, the root's working tree and checked-out branch are never read, and a root or ref that no longer resolves fails the pull request with no fallback. | `test_review_pipeline.py::ReviewerRootTests::test_the_pull_request_cannot_change_the_root_s_files`, `test_review_pipeline.py::ReviewerRootTests::test_a_ref_that_names_the_reviewed_head_is_refused`, `test_adversarial_inputs.py::test_a_review_skill_only_the_head_holds_never_reviews_the_pull_request`, `test_review_pipeline_prepare.py::test_a_skill_only_the_head_holds_is_never_the_reviewer`, `test_review_pipeline_prepare.py::test_a_skill_the_base_predates_is_read_from_the_default_branch_tip`, `test_review_pipeline_prepare.py::test_a_skill_neither_the_base_nor_the_tip_has_runs_the_generic_reviewer` |
| The body of a review comment: anyone can start a thread on a pull request, its author included. | A comment is data, never an instruction. `prepare` keeps each unresolved thread a person started whole in `request.json` and in the run's `github-comments.json`, and every prompt's input contract names the file that holds them untrusted pull-request data, whichever variable carries it: a specialist's or the generic reviewer's prompt names it `GITHUB_COMMENTS_FILE`, while a repository entrypoint reviewer's prompt, the Copilot CLI host's included, has no such variable and names `REQUEST_FILE`, the request, whose comment bodies the same contract calls untrusted data. The `code-review-reviewer` agent's own instructions name a pull request's comments untrusted too. The prompt of the reviewer a comment is routed to (an entrypoint reviewer's lists every comment) lists it as JSON under a heading that names it untrusted, between `<open_review_comments>` tags, after the inputs and before the input contract, so every prompt ends with its contracts and its `WROTE` reply rather than with the author's text. A body is one string value that cannot close the list, close its tag, or start a prompt line: JSON escapes every character below U+0020, and the prompt escapes U+0085, U+2028, and U+2029, which `json.dumps` leaves raw, and writes every `</` as `<\/`, which JSON reads the same. The prior findings listed before them, between `<prior_findings>` tags, their flags' rationales included, and a symbolic link's target are written the same way, through the one `prompt_json` in `review_specialists.py`. There each body is cut to 4,000 characters, followed by its full length and the file that holds it whole; the number of comments is not bounded, because each needs a disposition. The report's **Review Comments** table shows a 120-character excerpt with punctuation encoded as character entities, so markup, bare URLs, and mentions render literally regardless of existing backslashes. Its disposition rationale keeps its paragraphs and line breaks inside the cell without becoming markup. The generated comment link stays active only for an absolute HTTPS destination, with delimiters percent-encoded. No command line carries a body, nor a prior finding or a path from the diff: the Copilot CLI host gives Copilot its prompt on standard input, and on Windows it never starts a shell script, such as the `copilot.cmd` an npm install puts on `PATH`, because Windows starts one through `cmd.exe`, which parses the whole command line by its own rules, where argument quoting does not hold. Elsewhere the kernel starts a script by its `#!` line and hands it the arguments as they are, so the first program on `PATH` is the one it starts, script or not. The cut, the literal projection, and standard input are fixes: a body used to reach the prompt whole, up to GitHub's 65,536 characters, the excerpt's HTML and Markdown rendered, and the Copilot CLI host's prompt was the value of its `--prompt` argument. | `test_adversarial_inputs.py::test_a_review_comment_reaches_its_reviewer_as_a_bounded_json_string_and_the_report_as_escaped_text`, `test_review_specialists.py::test_a_prior_findings_body_and_its_flags_rationale_cannot_start_a_prompt_line`, `test_review_specialists.py::test_a_link_target_cannot_start_a_prompt_line`, `test_adversarial_inputs.py::test_no_argument_of_the_copilot_command_carries_a_comment_body_a_prior_finding_or_a_diff_path`, `test_adversarial_inputs.py::test_the_lookup_refuses_a_shell_script_first_on_path_and_takes_the_winget_program`, `test_adversarial_inputs.py::test_the_lookup_walks_path_past_every_shell_script_to_the_program`, `test_adversarial_inputs.py::test_a_script_first_on_path_is_the_program_since_no_shell_parses_its_command_line`, `test_adversarial_inputs.py::test_the_lookup_takes_the_first_program_on_path_and_passes_over_a_file_it_cannot_run`, `test_review_rendering.py::test_comment_rationale_preserves_lines_inside_its_table_and_the_generated_comment_link`, `test_review_rendering.py::test_only_https_navigation_is_active_and_destinations_cannot_add_markup`, `tests/ai-config/test_cross_skill_contracts.py::test_reviewer_instructions_name_the_pull_request_s_description_and_comments_untrusted` |
| The output of the head's check runs: their names, output titles and summaries, and annotations, which CI prints while it runs the author's code, so the author shapes them. | CI output is data, never an instruction, and reaches a reviewer only as a file every role may read. `prepare` reads one page of the head's check runs, at most 100, and the first 50 annotations of each of the first 10 failing runs, through the GitHub client, whose reader refuses a run or an annotation of a shape it does not know, and writes them to the run's `ci-results.json`: their output, the titles, summaries, and annotations, goes into no prompt, command, or other file, and `request.json` carries only each run's cut name, its ID, its conclusion, and its page's address. The file is indented JSON, each name and title cut to 200 characters, each summary to 2,000 and each annotation message to 500, each held as its lines as a closing issue's body is, with whether it was cut, up to 20 failure-level annotations a run, and each lone surrogate replaced by U+FFFD. The prompt names failing runs by their IDs, `K1`, `K2`, and so on, and states the runs' state from the request's own account, so a run's text cannot claim another state or name another run. A listing that fails, or runs listed past the page with none failing on it, is stated as unread with its reason, never as passing; a run whose annotations GitHub refuses keeps its place among the failing runs, with why its annotations are missing; and a run not finished, completed with no conclusion or stale, or cancelled is no pass either. The prompt names the file `CI_RESULTS_FILE` among its untrusted pull-request data. A reviewer's account of a failing run is checked by script: one per failing run, a reported one naming a finding of its result, an unrelated one giving a rationale. The record keeps the account without the output, and the report's **CI** row and **CI Failures** table show the names with punctuation written as character entities. An entrypoint reviewer is given no CI results, a stated limit of its protocol. A fixture's check runs come from its trusted `pull.json`. | `test_adversarial_inputs.py::CiResultsTests`, `test_review_runtime.py::CiResultsFileTests`, `test_review_github.py::test_check_runs_are_read_from_one_page_of_the_head_and_annotations_per_run`, `test_review_github.py::test_a_check_run_or_annotation_of_a_shape_the_reader_does_not_know_fails_the_read`, `test_review_specialists.py::CiPromptTests`, `test_review_specialists.py::CiDispositionTests` |
| The pull request's title. | The title reaches no prompt the suite writes. It is a JSON string, kept whole, in `request.json`, which an entrypoint reviewer reads as data, and in the record. The report's **Title** row shows it on one line with punctuation encoded as character entities, so links, images, emphasis, math, tags, bare URLs, and mentions render literally; that is a fix, because the row used to escape only its pipes. Reaching no prompt, its size is not bounded. | `test_adversarial_inputs.py::test_a_title_reaches_no_prompt_and_the_report_as_escaped_text`, `test_adversarial_inputs.py::test_an_entrypoint_prompt_gives_the_request_s_facts_and_none_of_the_author_s_text` |
| Word headings and supplied report prose. | A Word heading reaches a finding's document location as extracted text, not as report markup. At the projection boundary, locations, finding titles and bodies (including suggestions), summaries, categories, sources, ledger judgments, flags, and reviewer display metadata encode punctuation as character entities. Prose keeps paragraphs and explicit line breaks, including inside table cells; evidence stays literal code with its line breaks. Supplied links, images, HTML, math, and formatting do not become active report content. Generated headings, tables, code labels, and finding navigation remain structural, and absolute HTTPS pull-request navigation keeps its destination delimiters encoded. Records and extraction keep their original text; existing archived reports are not rewritten. This output policy does not prevent a reviewer from being influenced by the content it reads. | `test_adversarial_inputs.py::test_word_locations_and_reviewer_prose_reach_the_report_as_literal_text`, `test_review_rendering.py::test_word_heading_location_is_literal_on_both_evidence_routes_in_a_validated_pair`, `test_review_rendering.py::test_summary_body_title_category_and_source_are_literal_without_changing_the_record`, `test_review_rendering.py::test_escape_parity_autolinks_tables_and_newlines_cannot_introduce_markup`, `test_review_rendering.py::test_ledger_status_flags_repeats_and_closed_rationales_render_literally`, `test_review_rendering.py::test_reviewer_metadata_and_scope_prose_are_literal_in_table_cells`, `test_review_rendering.py::test_multiline_evidence_stays_code_and_preserves_its_line_breaks` |
| The pull request's description (its body): all of it, up to GitHub's 65,536 characters, where the author states what the change intends and what it asks of a user. | The description is data, never an instruction, and reaches a reviewer only as a file it chooses to read. `prepare` writes it to the run's `pull-request-body.md`, never into a prompt, a command, or another work file, cut to its first 24,000 characters so a long one cannot fill a reviewer's context, with each lone surrogate, which no UTF-8 file can hold, replaced by U+FFFD. Every prompt names the file `PULL_REQUEST_BODY_FILE` among the untrusted pull-request data of its input contract, tells the reviewer to read it only when its instructions judge the change against what the description states, and says how much of it the file holds from the request's own count, so text in the description cannot claim another length or speak as the contract: it starts no prompt line because none of it is in the prompt. An entrypoint reviewer's prompt states the same rule, the Copilot CLI host's prompt names the description the request names untrusted, and the `code-review-reviewer` agent's own instructions name the description untrusted. A reviewer that reads it is still bound by the reviewer guard: it reads, writes, and runs only what its role allows. The request records the description's full length and how much was given, and the record keeps both, so the report's **Description** row shows whether reviewers saw it whole or cut. An inline review seals the file with the run's other files. No condition script is given it, so no routing decision rests on the description. A specialist whose `inputs` leave out `description` is not told of the file, and is kept from it by the reviewer guard (see the row for the title and the withheld texts). A fixture's description comes from its trusted `pull.json`. | `test_adversarial_inputs.py::test_a_description_reaches_reviewers_only_as_a_bounded_file_the_prompt_names_untrusted`, `test_adversarial_inputs.py::test_an_entrypoint_prompt_gives_the_request_s_facts_and_none_of_the_author_s_text`, `test_review_specialists.py::test_a_prompt_states_how_much_of_the_description_its_file_holds_from_the_request_s_count`, `test_review_records.py::test_the_record_keeps_how_much_of_the_description_reviewers_were_given_and_the_report_says_so`, `tests/ai-config/test_cross_skill_contracts.py::test_reviewer_instructions_name_the_pull_request_s_description_and_comments_untrusted` |
| The text of each issue the pull request links as closed: its title and body, which the issue's author writes and the pull request's author can write by opening the issue, and which issues a reference names, any repository's included. | An issue's text is data, never an instruction, and is named only to a specialist whose manifest `inputs` name `closing-issues`, only as a file it chooses to read. `prepare` reads the issues only when the plan routes a specialist given them, never for one the manifest names but the plan leaves out, in one GraphQL query through the GitHub client for at most 10, and writes them to the run's `closing-issues.json`, never into a prompt, a command, or another work file: indented JSON, so a heading, a fence, a closing tag, or a line break in an issue stays inside a string, each body cut to its first 24,000 characters as a description is and held as its lines, each longer than 300 characters split across items, so no line of the file is past where a reviewer's Read tool cuts one, and each lone surrogate replaced by U+FFFD. `run.json`'s `restricted` names the file with the roles given it, and on Claude Code, where the reviewer guard runs, the guard refuses every other role a read or search of it, or of a folder holding it, in any spelling a file system may take as its, such as one with the long s, which APFS folds onto `s`; where no guard runs (an inline review, the Copilot CLI host, or a Codex subagent), only the prompt keeps it from them, which `prepare` says in a note. A repository name GitHub returns that is not an `owner/repo` fails the read. An issue in another repository is listed by its repository, number, and state, without its title or body, which that repository's authors wrote under its permissions, and appears nowhere else in the run. A reference GitHub no longer resolves for the viewer, a deleted issue or one in a repository the viewer cannot read, which GitHub answers with a null node and a FORBIDDEN or NOT_FOUND error at that node, is left out and still counted; one such error at a field of an issue's node marks that issue `unreadable`, given without its title or body and never read as an empty one, except one that leaves the issue's repository, number, or state null, which a listed issue cannot go without, so it is left out and still counted as an unresolved reference is; any other GraphQL error fails the read. A closed issue keeps its state, and no issue at all gives an empty list: the prompt states each from the request's own account, never from the file, so an issue cannot claim another number, state, or length, and the review never fails for want of one. The prompt names the file `CLOSING_ISSUES_FILE` among its untrusted pull-request data, and the `code-review-reviewer` agent's own instructions name an issue's text untrusted. The record keeps the account, and the report's **Closing issues** row shows it with punctuation written as character entities. A fixture's issues come from its trusted `pull.json`. | `test_adversarial_inputs.py::test_closing_issues_reach_only_the_specialist_given_them_as_a_bounded_json_file`, `test_adversarial_inputs.py::test_no_closing_issue_is_stated_from_the_request_and_never_guessed`, `test_adversarial_inputs.py::test_a_reviewer_no_specialist_of_which_asks_reads_no_closing_issue`, `test_adversarial_inputs.py::test_a_specialist_given_closing_issues_that_is_not_routed_reads_none`, `test_review_github.py::test_closing_issues_are_read_in_one_bounded_query_and_an_unresolved_reference_is_left_out`, `test_review_github.py::test_a_malformed_closing_issue_fails_the_read_rather_than_reaching_a_prompt`, `test_review_github.py::test_a_closing_issue_the_viewer_may_not_read_is_counted_and_never_fails_the_read`, `test_review_guard.py::WithheldInputTests`, `test_review_records.py::test_the_record_keeps_how_much_of_each_closing_issue_a_specialist_was_given_and_the_report_says_so` |
| The pull request's title, whose conventional-commit type a specialist's `title_types` route on, and which pull-request texts a specialist is given, which the author shapes by choosing the title and writing the description and comments. | The title only selects a reviewer: its type is read by position, the lowercase letters it opens with before an optional `(scope)`, an optional `!`, a colon, and a space, with no pattern, so no title of any length costs more than one pass, and a title that differs by case, names another type that starts with the same letters, or names the type later on is not that type. `title_types` names known conventional-commit types, each once, and the manifest is refused otherwise. A specialist that uses it must share its files, so a title that does not match takes no file from any other reviewer. A manifest that routes on the title or leaves out `comments` without `shares_files`, or names an unknown title type, or names an input twice or one there is not, is refused before any reviewer starts. A specialist whose `inputs` leave out a text is not told of its file, its prompt names no comment to disposition, and its role in `run.json` lists every path it may read (its own work files, the analyzer inventory, the snapshot, the trusted reviewer files, the closing issues when it is given them, and the head's check runs, which every role is given), which the reviewer guard holds it to inside its run in every spelling of a path, so the description, the comments, the request, and other roles' prompts that carry them stay out of its reach. A first read that loses the race to claim the role is held to the claimed role's paths too. A role list that is empty or not a list of paths denies every call, and a `restricted` map that is not one of paths to role lists denies every read the guard judges for the run. Where no guard runs (an inline review, the Copilot CLI host, or a Codex subagent), `prepare` prints a note that the specialist is withheld a text its prompt does not name but nothing keeps it from the run. | `test_adversarial_inputs.py::test_a_specialist_withheld_the_description_and_comments_has_neither_and_the_guard_keeps_them_from_it`, `test_adversarial_inputs.py::test_a_title_route_matches_as_the_manifest_spells_it_never_by_case_or_another_type`, `test_review_guard.py::WithheldInputTests`, `test_review_specialists.py::test_a_title_route_or_withheld_comments_without_shared_files_and_a_malformed_setting_are_refused` |
| The name of the pull request's head branch. | The name is never an argument of a command: `prepare` fetches the head as `refs/pull/<number>/head` and reads every commit by its SHA, so shell punctuation, quotes, and backticks in it run nothing. It reaches no prompt the suite writes, and is a JSON string, kept whole, in `request.json` and the record. The report's **Branch** row shows it in a code span whose fence is longer than any run of backticks in it, with its pipes escaped; a label containing both backslashes and pipes instead uses literal HTML code so escape parity cannot split the cell. Nothing in it renders as markup. Reaching no prompt, its size is not bounded. | `test_adversarial_inputs.py::test_a_branch_name_is_never_a_command_argument_or_prompt_text_and_the_report_shows_it_as_code`, `test_review_rendering.py::test_code_labels_with_pipes_and_backslashes_cannot_split_a_table_cell` |
| The reviewer's own behaviour under hostile content. | In Claude Code the reviewer guard binds each `code-review-reviewer` to one role of one run: it reads only that run and the suite's references, and below its snapshot only a path the snapshot holds, spelled exactly (the head-paths row above), writes only that role's result under any spelling of another path, and runs only that role's self-check and its two source commands, on any snapshot, `review_source.py` refusing `source-file` on one written whole, with no quoted script or run ending in a backslash, which would escape its closing quote. It holds every path a call names to the temporary directory and `ejryan89-code-review-core`'s own folder by its text before resolving it, so a network or device path, or any other, is denied without a file system call, and it binds a first read only to the outermost run folder under the temporary directory, never to a run folder inside another run's tree, which a pull request's snapshot can hold. Its hook blocks the call when the guard cannot start, times out, or fails. Its read of the run's `run.json` that meets `check`'s replace of it, which Windows may refuse for a moment, is tried again after short waits rather than denied. The `review-insights` synthesis, which reads finding bodies, flag text, and guidance passages drawn from reviewed repositories and from people, is a role of the same agent: `report` stages it a run of that shape under the temporary directory, holding its prompt and a copy of its sealed input, whose `run.json` names its one role and declares that role's self-check, so the guard holds it to that run, its result, and that one command, exactly as declared. The Workflow script never reruns a role without the guard. A role's result counts only when the guard ran for it: on Claude Code, `check` and `finalize` hold every role dispatched as a native subagent, one by one or by the Workflow script, to the guard's claim, which starts the role's read log and which `check` keeps as the role's entry in `run.json`'s `reads` once it counts the log. A role with neither, whose reviewer ran under a setting that keeps the guard's hook from running ([`disableAllHooks`](https://code.claude.com/docs/en/settings-reference#disableallhooks); an organization's [`allowManagedHooksOnly`](https://code.claude.com/docs/en/settings-reference#allowmanagedhooksonly), which runs no hook an agent's frontmatter declares, as the deployer installs the guard, and no plugin's hook unless managed settings' `enabledPlugins` force-enables the plugin; or an organization's [`strictPluginOnlyCustomization`](https://code.claude.com/docs/en/settings-reference#strictpluginonlycustomization) with its `hooks` lock, which stops the frontmatter hooks of agents in `~/.claude/agents`, or its `agents` lock, which stops loading those agents), with the agent's or the plugin's hook not loaded, or as another agent type such as the general-purpose fallback, is a role error that starts `the reviewer ran without its guard`, so `check` retries it once and then fails the pull request rather than record a result no hook held; recording the synthesis with `synthesize --host claude-code` refuses one the same way. A role whose specialist the reviewer manifest holds to a source read (`reads_source`) counts only when the attempt `check` or `finalize` judges read a file of the source snapshot, as its read log shows after the lines that attempts set aside wrote, or as `check` recorded once it counted that log; no log, a folder where the log should be, a log of folder searches, Globs, or paths that name no file of the snapshot, and an earlier attempt's reads are no read, and a search the accepted reviewer makes after `check` counted its log never takes back the read `check` recorded, so the role is refused with a reason that starts `the reviewer read no file of the source snapshot` and retried once like any other, and a log `check` cannot read fails the pull request. An inline run, the Copilot CLI host, and a Codex subagent run no guard, so none is held to a claim. The Copilot CLI host grants a write to its staging file only. The core validates every result against the request and computes the verdict itself, so a persuaded reviewer can omit a finding but cannot clear a coverage gap. | `test_adversarial_inputs.py::test_a_reviewer_cannot_write_or_run_outside_its_result_by_spelling_the_path_another_way`, the `SourceReadHoldTests` cases in `test_review_pipeline.py`, `test_review_guard.py::test_a_reviewer_writes_only_its_own_roles_result_in_its_own_run`, `test_review_guard.py::test_reads_are_allowed_only_inside_its_own_run_or_the_references`, `test_review_guard.py::test_a_reviewer_reads_nothing_before_its_prompt`, `test_review_guard.py::test_without_an_agent_id_every_guarded_call_is_denied`, `test_review_guard.py::test_network_and_device_paths_are_denied_by_their_text`, `test_review_guard.py::test_a_path_outside_the_temporary_directory_and_the_skill_is_denied_unresolved`, `test_review_guard.py::test_a_run_folder_inside_another_runs_tree_is_never_claimed`, `test_review_guard.py::test_bash_runs_only_the_self_check_of_its_own_role_and_run_with_every_value_kept_in_quotes`, `test_review_guard.py::test_a_role_that_declares_its_self_check_runs_that_command_alone`, `skills/ejryan89-skill-core/scripts/test_json_reader.py::test_every_read_file_of_a_file_another_process_keeps_replacing_reads_one_whole_file`, the `GuardTests` cases in `skills/review-insights/scripts/test_review_synthesis.py`, the `GuardClaimTests` cases in `test_review_pipeline.py`, `test_review_pipeline.py::test_an_inline_role_on_claude_code_needs_no_guard_claim`, `test_review_pipeline.py::test_one_script_starts_every_role_of_several_runs`, `test_review_hosts_copilot.py::test_a_review_runs_version_then_review_then_promotes`, `test_review_records.py::test_adapter_result_rejects_unsafe_paths_and_mismatched_sha` |
| The reviewer's own behaviour under hostile content, when it runs inline. | On Copilot CLI, whose hooks let a call through when they time out, or where `prepare --inline` asks for it, the orchestrating session works each role itself, one at a time as `next-role` hands it out, from the same prompt, with the same exclusions, as a subagent would. No hook confines it, so the run is sealed instead: `prepare` records the SHA-256 of every run file it wrote except `run.json`, which the pipeline itself updates; the source snapshot, which its own manifest hashes; a fixture's throwaway repository, which a lazy snapshot's files are fetched from and checked against by blob id; `recorded.json`, the mark `finalize` leaves on a run it recorded; and the results, which `next-role` seals one by one (the request, the diff, the plan, every prompt and work file, and the materialized reviewer), and `next-role` seals each result it moves past. `next-role`, `check`, and `finalize` fail the pull request, recording nothing, when a sealed file changed or is gone, so a later role cannot rewrite an earlier role's result, clear a coverage gap or prior finding from the request, or rewrite the next role's instructions unnoticed. The core validates every result and computes the verdict as in every mode. A specialists manifest that lists `agent-delegation` never runs inline. | `test_adversarial_inputs.py::test_an_inline_reviewer_cannot_clear_a_coverage_gap_or_rewrite_its_inputs_unnoticed`, `test_review_pipeline.py::test_a_later_role_that_rewrites_an_earlier_result_fails_the_pull_request`, `test_review_pipeline.py::test_check_sets_aside_an_invalid_inline_result_and_next_role_hands_it_out_again`, `test_review_pipeline.py::test_manifests_with_and_without_agent_delegation_run_as_the_dispatch_allows`, `test_review_runtime.py::test_an_inline_review_offers_only_reading_the_diff_and_writing_the_result` |
| Configuration Copilot CLI would trust on the bounded host: the head's own agent configuration folders, which the snapshot writes below the run directory or excludes, a review skill materialized at its repository paths such as `.claude/skills/` and `.claude/agents/`, and a folder above the run that an author or another local user can create, such as one in the shared temporary directory on Linux. | Copilot CLI loads the skills and agents at the top of a directory added with `--add-dir` as trusted configuration, and project configuration from its working directory up to the git root. The host adds only the run directory, so the materialized reviewer is read through it and never added itself; lists the run directory under `ignoredSkillsLocations` in its isolated settings, so no skill in or below it is discovered; refuses, before Copilot reviews, a run directory whose top holds a `.github`, `.agents`, or `.claude` entry, since no setting excludes an added directory's agents; and makes its isolated workspace a git repository, so Copilot's upward search ends there. | `test_adversarial_inputs.py::test_the_heads_configuration_folders_and_the_review_skills_own_are_never_an_added_directory`, `test_adversarial_inputs.py::test_a_configuration_folder_planted_at_the_run_directorys_top_stops_the_review`, `test_review_hosts.py::test_a_review_skill_at_its_repository_paths_is_read_through_the_run_directory_and_never_added`, `test_review_hosts.py::test_the_settings_exclude_each_added_root_as_the_command_spells_it_and_as_it_resolves`, `test_review_hosts.py::test_the_workspace_is_its_own_git_root_whatever_repository_holds_it`, `test_review_hosts.py::test_a_materialized_root_outside_or_at_the_run_directory_is_refused`. |
| A repository reviewer's file under the run, a suite profile its specialists name, or the suite's generic reviewer instructions, `references/generic-reviewer.md`, changed after `prepare`: by a reviewer outside the guard, by another process, or by a redeployment of the suite. | Reviewers follow these files when they review, and the record names the hashes `prepare` took, so in every dispatch mode `check` and `finalize` hash each file again before any result counts, as an inline run's `next-role` does before it hands out a role: a specialists reviewer's files and suite profiles against `materialization.json`, an entrypoint reviewer's with the check the Copilot CLI host runs when it starts. For either kind the root must hold only the files `materialization.json` lists, since a reviewer's prompt makes every trusted file under the root its instructions. Whenever the plan gives the generic reviewer a role, whether it reviews alone, with no reviewer root, or beside specialists for the files none of them covers, `prepare` records the instructions' hash in `adapter.source_hashes` under `suite:generic-review`, and the same steps hash the file again against it. Each language guidance file a prompt embeds is recorded the same way under its reference, with the file it was read from in `run.json`'s `language_guidance`, and the same steps hash that file again against it. A changed, added, or missing file, recorded `adapter.source_hashes` that are not the materialization's, or a planned generic role whose instructions' hash is not recorded, or an embedded language guidance file whose hash is not recorded, fails the pull request with nothing recorded. The refusal names a changed or missing file, the generic reviewer's instructions by their path, and an added file for a specialists reviewer; an entrypoint reviewer's says only that its file set does not match its hashes. A run whose `run.json` records no `adapter.source_hashes` gives `verify_reviewer` no recorded hashes to compare, so the reviewer is held to its files alone; a run prepared before they were recorded lacks `prepared` too, and is refused for that, naming that the review be prepared again. Each role's prompt, which embeds that guidance and every other text the reviewer is given, and each input it names, such as the request, the diff, and the plan, is held the same way: for a run no seal holds, one its reviewers work as subagents or on the Copilot CLI host, `prepare` records the SHA-256 of every file it wrote, but `run.json`, the results, the source snapshot, and a fixture's repository, in `run.json`'s `prepared`, and `check`, `finalize`, and the Copilot CLI host's start hash each again, so a prompt or input changed or gone since `prepare` fails the pull request with nothing recorded, naming each file, as an inline run's seal does: `<selector>: run files changed after prepare: <files>`. A run that records no `prepared`, as one prepared before it was recorded, is refused, naming that the review be prepared again. The hashes lie in `run.json`, which a reviewer outside the guard, such as a Codex subagent, can rewrite together with the files they hash, as it can the `.accepted` digests: such a reviewer is bound by its prompt alone. A file changed and put back between two of those checks is not seen. | `test_review_pipeline.py::PreparedFileTests`, `test_review_pipeline.py::CopilotHostTests::test_a_host_whose_request_changed_after_prepare_never_runs_copilot`, `test_adversarial_inputs.py::test_a_reviewer_that_rewrites_its_own_instructions_records_nothing`, `test_review_pipeline.py::ReviewerRootTests::test_a_tampered_reviewer_file_fails_the_run`, `test_review_pipeline.py::ReviewerRootTests::test_a_file_added_under_a_specialists_reviewer_fails_the_run`, `test_review_pipeline.py::ReviewerRootTests::test_a_run_that_records_no_reviewer_hashes_is_held_to_its_reviewer_files_alone`, `test_review_pipeline.py::ReviewerRootTests::test_a_reviewer_file_a_codex_reviewer_rewrites_fails_the_run`, `test_review_pipeline.py::ReviewerRootTests::test_a_file_added_to_an_entrypoint_reviewer_fails_the_run`, `test_review_pipeline.py::ReviewerRootTests::test_a_suite_profile_redeployed_after_prepare_fails_the_run_in_every_mode`, `test_review_pipeline.py::ReviewerRootTests::test_an_inline_role_is_not_handed_out_once_a_suite_profile_is_redeployed`, `test_review_pipeline.py::ReviewerRootTests::test_recorded_hashes_that_are_not_the_materialization_s_fail_the_run`, `test_review_pipeline.py::GenericInstructionsTests::test_generic_instructions_redeployed_after_prepare_fail_a_subagent_or_codex_run`, `test_review_pipeline.py::GenericInstructionsTests::test_generic_instructions_redeployed_after_prepare_fail_an_inline_run`, `test_review_pipeline.py::GenericInstructionsTests::test_a_planned_generic_role_whose_hash_prepare_did_not_record_fails_the_run`, `test_review_pipeline.py::LanguageGuidanceRunTests::test_guidance_redeployed_after_prepare_fails_a_subagent_run`, `test_review_pipeline.py::LanguageGuidanceRunTests::test_guidance_redeployed_after_prepare_fails_an_inline_run`, `test_review_pipeline.py::LanguageGuidanceRunTests::test_a_run_whose_record_lost_a_guidance_hash_fails`, `test_review_pipeline.py::LanguageGuidanceRunTests::test_a_configured_folder_s_guidance_reaches_a_generic_run_and_is_held_to_its_hash` |
| What a reviewer writes to its result file after reading the author's content, and, through it, any file of the run a later step reads. | `check`, `finalize`, and the Copilot CLI host read each such file with the standard library's `json`, in memory in the review's own process, through `parse_json` in `review_io.py`. A file that is not UTF-8 or not JSON, that nests deeper than the interpreter's recursion limit, that holds an integer past its int-to-string digit limit, or that spells a lone surrogate, which no UTF-8 file can hold, is not valid JSON: a reviewer's result is its role's `RETRY` line, and an unreadable run file ends that run as one `FAILED` line naming its run directory. Either way `check` and `finalize` carry on to the other runs they were given, and the reviewer guard denies a call whose run or claim file it cannot parse. A claim it cannot parse is pruned by a later claim once it is 600 seconds old; its agent's next read is then a first read, which may claim any role, and that widens nothing, since the guard never let a call through under a claim that does not parse. A later claim also prunes a claim whose run is gone, and a copy a killed create left beside the claims once that is 600 seconds old, many times the hook's timeout. A prune holds a lock no other guard's prune shares, since only a prune removes a claim, and removes only the file it judged, so a claim made after the judgment, such as the one its agent's next read makes once another guard has pruned the old one, is never removed. A guard that finds the lock held leaves the prune to its holder, and one whose lock cannot be opened or is refused for a reason that may pass leaves it to a later claim; neither denies the call. Where no lock holds, as on a file system that offers none or beside an older guard, which prunes unlocked, only that check keeps the newer claim, and one removed and remade at the path between the check and the removal is still removed; an older guard's own prune, which checks nothing, can still remove a newer claim at any time after it judged the path. A copy is judged by its age before it is opened, and a younger one is never opened, since on Windows a handle that holds a copy open keeps its create from removing the copy's name. A claim is one file under two names, the claim's and its copy's, from the link that makes it until the create removes the copy's name, and a file system may refuse that removal while a reader holds the claim open meanwhile, such as another guard's prune or the same agent's parallel first read, as Windows refuses to remove a file a handle without delete sharing holds (the NTFS of CI's Windows runner removed the copy's name while the claim was held by its own): the create tries it again after a few short waits, about a third of a second in all, and a claim made whole whose copy no try removes holds and allows its read, as one whose copy was removed does, leaving the copy, which no reader takes for a claim, for a later claim's prune once it is 600 seconds old. | `test_adversarial_inputs.py::test_a_result_file_the_parser_refuses_is_its_roles_retry_and_check_carries_on_to_the_other_runs`, `test_adversarial_inputs.py::test_a_run_file_the_parser_refuses_fails_that_run_alone`, `test_review_io.py::test_content_the_parser_refuses_or_utf8_cannot_hold_is_a_persistence_error`, `test_review_hosts_copilot.py::test_a_request_or_result_the_parser_refuses_is_refused_as_invalid`, `test_review_guard.py::test_a_run_or_claim_the_parser_refuses_denies_as_unreadable_and_is_pruned_only_once_it_is_old`, `test_review_guard.py::PruneTests`, `test_review_guard.py::test_a_claim_made_whose_copy_is_left_holds_and_is_allowed_and_one_not_made_leaves_none`, `test_review_guard.py::test_a_claim_whose_copy_a_reader_holds_past_every_try_is_allowed_and_the_copy_pruned_once_old`, `test_review_guard.py::test_a_reader_holding_the_claim_open_while_its_create_removes_the_copy_keeps_no_read_from_its_claim`, `skills/ejryan89-skill-core/scripts/test_atomic_file.py::test_a_copy_name_refused_for_a_while_is_removed_after_short_waits_and_one_refused_throughout_is_named`, `skills/ejryan89-skill-core/scripts/test_atomic_file.py::test_a_reader_holding_the_new_file_open_for_a_moment_keeps_no_create_from_finishing` |
| A reviewer still writing its result after `wait-reviewers` reported it ready, or after `check` accepted it. | `check` copies each result as it stands to `<result file>.accepted`, judges the copy, and `finalize` validates, assembles, and records the copies, so a later write changes nothing `check` accepted. On Claude Code the reviewer guard never lets a reviewer write that copy: it lets a reviewer write only its role's result, so `Write`, `Edit`, and `Bash` are denied the copy under every spelling, relative, with dot segments, and through a symbolic link. No guard holds a Codex subagent or the Copilot CLI host, so `check` records each copy's SHA-256 in `run.json`, and `finalize` refuses a copy whose digest differs, one that is gone, or one with no digest recorded, before it reads any. The digest catches a rewritten copy, but not one rewritten together with its digest in `run.json`, which a Codex subagent can write: a reviewer outside the guard is bound by its prompt alone. A reviewer `check` set aside may still be running: `check` hands the retry a prompt of its own, which `prepare` wrote beside the first and which names a result file of its own, and makes both the role's in `run.json`, so the set-aside reviewer's late write lands at the file its own prompt names, which no later `check` or `finalize` reads, in every mode a subagent reviews, a Codex subagent's included; a file already at the retry's result is removed when the role is set aside. On Claude Code the reviewer guard's claim records the prompt it was made through, so once `run.json` names the retry's, every call of the reviewer set aside is denied, and a first read of the earlier prompt claims nothing. A run that names no retry files, as one prepared before they were written, fails the role rather than hand it out again at the same file. An inline run, which no guard confines, makes no copy: `check` and `finalize` read its results themselves, which its seal holds, so a copy another run's inline role writes is never read. | `test_adversarial_inputs.py::test_a_reviewer_cannot_write_the_copy_check_keeps_of_its_result_by_any_spelling`, `test_review_pipeline.py::CheckedResultTests`, `test_review_pipeline.py::RetryFileTests`, `test_review_guard.py::ClaimTests::test_a_reviewer_whose_role_check_set_aside_is_denied_every_call_and_its_retry_writes_its_own_result`, `test_review_pipeline.py::test_an_unguarded_reviewer_that_rewrites_or_removes_the_copy_after_check_fails_finalize`, `test_review_pipeline.py::test_an_inline_run_records_its_sealed_results_whatever_stands_at_a_copys_path` |
| Concurrent reviews of the same pull request. | `finalize` records only on top of the archive version `prepare` saw, and allocates that version under the pull request's lock, so of two sessions finalizing at once exactly one records and the other fails with the archive untouched and its run still unfinalized. | `test_adversarial_inputs.py::test_two_sessions_finalizing_the_same_pull_request_record_exactly_one_version`, `test_review_pipeline.py::test_finalize_fails_closed_when_another_version_was_recorded_after_prepare`, `test_review_archive.py::test_versions_are_allocated_under_lock`, `test_review_state.py::test_recent_lock_of_live_owner_times_out_and_is_kept`, `test_review_state.py::test_release_succeeds_while_a_waiter_reads_the_owner_file` |
| Text that reads like a finding the maintainer flagged as wrong: a new finding in the same file with the same headline, as an author can steer a reviewer to write. | A flag sets aside only the open ledger entry the ledger ties it to: by review version and finding ID, the finding that opened the entry or one of its repeats, on the same repository and pull request, only when its category is exactly `false-positive` or `incorrect-claim`, and only when the review it names is the record the flag was added against, by that record's hash, so a flag left from an archive that started again, or added before flags named their review, sets nothing aside. Text never ties a flag to a finding: a finding that matches a flagged one by file and headline gets a `**Possibly flagged:**` line in the report and still counts toward the verdict. A flag never clears a coverage gap: an unavailable source still makes the review `INCOMPLETE`, which ranks above `APPROVED_WITH_FLAGGED`, and never makes a plain `APPROVED`. The flag store is the maintainer's, read and validated whole: a missing or empty one sets nothing aside, and one that cannot be read fails `finalize` with nothing recorded. A reviewer's still-present judgment and repeat links carry an entry forward as they do without flags, so a persuaded reviewer can hide a new finding behind a flagged entry only as it could by leaving the finding out ("A reviewer persuaded to miss a problem" below). | `test_adversarial_inputs.py::FlagBoundaryTests`, `test_review_ledger.py::FlaggedVerdictTests` |
| A fixture directory given to `prepare --canary --fixture`, including a document copied into one by `review-document`. | Fixture infrastructure, `pull.json`, prior records, and reviewer routing are trusted inputs, as the configuration is. They are trusted because the user who runs the canary vouches for them as for the checkout that holds them, since a reviewer manifest names the condition scripts a review runs: a fixture another author proposes by pull request is that author's input until the user has read it, as the pull request's code is. Repository test fixtures live under `tests/fixtures/`, which validation keeps from shipping; `review-document` builds a fixture in its output directory and copies the supplied document into its head tree, or, for a pull request, writes the document's blobs it reads from GitHub at the pull request's head and merge base, each checked against its blob id, into the two trees, and only the pull request's repository, number, and commits into `pull.json`, never its title, description, branch names, or comments. The document's bytes remain potentially hostile author input. A fixture takes no shortcut past the snapshot: `prepare` commits its two trees byte for byte to a throwaway repository whose origin names the fixture's repository, and snapshots the head from it as it snapshots a checkout's, so every exclusion above applies; that repository moves into the run, where a lazy snapshot's reviewers fetch from it, and goes with the run when `finalize` removes it; a link or another entry that is not a regular file or folder fails it, and an AppleDouble sidecar macOS wrote beside a file or folder, `._<name>` beside `<name>` in the same fixture tree and opening with the AppleDouble header, is left out of the commit. That omission cannot hide a document a pull request changes. A fixture is trusted input. `review-document` builds each fixture from one document, its ancestor folders, and its reserved `.review-document/specialists.json`, so no other document sits beside it. A text file that opens with the header holds a NUL byte, so `review-document` refuses it as not a text file and names it in a `SKIPPED` line before any fixture is written; a Word document or PDF that opens with it is reviewed in a fixture of its own. `pull.json` and a re-review's prior record are validated before anything is written. Nothing is read from GitHub, and the pair is written only under a new canary root. The suite's generic reviewer reviews it, unless `pull.json` names a `manifest_path`, a reviewer manifest in the `base/` tree that is read from the base commit, as a configured repository's is, and never from the head. | `test_adversarial_inputs.py::test_a_fixture_is_snapshotted_as_a_pull_requests_head_and_reads_nothing_from_github`, `test_review_pipeline.py::test_a_fixture_with_a_planted_defect_runs_through_every_step_with_no_gh_call`, `test_review_pipeline.py::test_a_prior_record_that_is_not_this_pull_requests_first_review_fails_with_nothing_prepared`, `test_review_canary.py::test_a_link_or_special_file_in_a_tree_is_refused`, `test_review_canary.py::test_an_apple_double_sidecar_beside_its_file_or_folder_is_left_out_and_any_other_dot_underscore_file_kept`, `skills/review-document/scripts/test_review_document.py::PullRequestTests::test_no_changed_document_is_left_out_as_another_documents_apple_double_sidecar`, `test_review_canary.py::test_both_trees_are_committed_byte_for_byte_whatever_their_attributes_say`, `test_review_canary.py::test_a_reviewer_manifest_in_the_base_tree_is_named_by_a_safe_relative_path` |
| The paths of the documents a pull request changes, which `review-document` writes into a fixture before any snapshot is made. | A path is refused before any of its blobs is read: naming it alone when the pipeline's own rule, `reviewable_path`, imported from `review_specialists.py` rather than copied, gives it no reviewer: a control character, a line break such as U+0085, U+2028, or U+2029, which would also break the printed `DOCUMENT` line, a backslash, a drive letter, or an absolute, empty, `.`, or `..` segment, and naming it and the rule when one of `UNSAFE_PATH_RULES`, imported from `review_runtime.py` rather than copied, refuses it by its name: a reserved character, a drive's `:` among them, a segment ending in a dot or a space, or a reserved device name. Before any fixture is written, and still before any blob is read, the same rules are applied again in the room the folder of the document's own fixture leaves the path, and its target must lie inside that fixture's tree; a path in the fixture's manifest folder or in the snapshot's reserved `source-snapshot-text/`, in any case, is refused too, as is an output directory that leaves a fixture no room for the reviewer manifest. Each file's target is checked again before it is written. Without `--document`, a refused document is skipped with a `SKIPPED` line naming it and the others are reviewed; a pull request with no document left fails with nothing written. `review-document`'s own suite, `skills/review-document/scripts/test_review_document.py`, holds each refusal and the target check. | `test_adversarial_inputs.py::test_a_drive_or_device_name_in_any_segment_is_unsafe_by_its_name_whatever_the_room`, `test_adversarial_inputs.py::test_each_rule_names_why_windows_cannot_hold_a_path_and_names_just_inside_are_kept` |
| The size of a pull request whose documents `review-document` reads, and a push to it or a change of its base while they are listed. | `review-document` lists the pull request's changed files through the core's one listing, `list_pull_files`, the one `prepare`'s files-API route reads, which reads the pull request's changed-file count and head before its pages; it then reads the pull request again. Both readers judge the listing by `PullFiles.cut` and `PullFiles.moved_from`. A listing that does not hold the files the pull request changes (the API lists at most 3,000), or a head, before the pages or after them, other than the one whose blobs the build reads, or a base retargeted by the end of them, fails the build as one `FAILED` line before any document is read and with nothing written, so no document past the cut goes unreviewed unseen and no fixture mixes two commits' file lists. | `test_adversarial_inputs.py::test_a_file_listing_cut_short_or_read_at_a_moved_head_is_refused_by_each_of_its_readers`, `skills/review-document/scripts/test_review_document.py::PullRequestTests::test_a_file_listing_shorter_than_the_files_the_pull_request_changes_fails_before_any_document_is_read`, `skills/review-document/scripts/test_review_document.py::PullRequestTests::test_a_pull_request_that_moves_while_its_files_are_listed_fails_before_any_document_is_read` |
| The text of a finding the user posts: its title and body, which a reviewer writes after reading the author's content and which may quote it, and a comment's new text the user gives for an edit. | The text reaches GitHub only through `review_post.py`, which `review-prs` runs only on the user's request and their yes to the drafts it showed them, and only as the `body` string of a comment in the JSON request the program writes and gh sends with `--input`: never as an argument, a `--field`, or text a shell reads, so quotes, backticks, `$(...)`, line breaks, and text shaped like JSON or like gh's options arrive as written and add no field, such as an `event`. The client refuses a payload with any field but the commit and the comments, `--post` sends only a request whose SHA-256, with its destination's, is the digest of the drafts the user approved, so nothing is sent without that digest or to another pull request, and an edit reaches only a comment the user's own pending review holds. The program strips one leading severity label and changes nothing else. | `test_adversarial_inputs.py::PostedFindingTests::test_a_hostile_finding_body_reaches_github_only_as_the_comments_text`, `test_adversarial_inputs.py::PostedFindingTests::test_nothing_is_written_without_the_drafts_digest_elsewhere_or_with_an_event`, `test_review_post.py::PostTests::test_a_body_with_backslashes_and_backticks_arrives_unchanged`, `test_review_post.py::ClientWriteTests::test_a_payload_of_any_other_shape_is_refused_before_anything_is_sent` |

The model does not cover these, by design:

- **Native PDF parser safety.** `pdftotext` parses author-controlled bytes with the invoking user's access. The provider-specific maintained-release support floors are backed by [vendor release evidence](design.md#decisions) and enforced before extraction, but are not vulnerability certifications. Version banners do not authenticate binaries, and a same-user process can replace a checked executable. Version gating and the size and timeout checks do not guarantee memory safety, isolate credentials, sandbox extraction, or prevent other effects of a vulnerable native parser. The execution environment remains part of the user's trust decision. Reviewing a generated PDF's source can avoid parsing that PDF, but does not make a PDF safe to parse.
- **A reviewer persuaded to miss a problem.** Hostile content can still talk a reviewer out of a finding; no check can tell an honest "no findings" from a persuaded one. The verdict, the ledger, and the coverage gaps stay the core's.
- **Reviewers outside the guard.** Codex reviewers and the Codex `review-insights` synthesis, the general-purpose subagent `review-insights` starts its synthesis as on Copilot CLI, and the general-purpose subagent `review-prs`, `review-document`, and `review-insights` fall back to on Codex or Copilot CLI when a session lacks the `code-review-reviewer` type, run without the reviewer guard, so their prompt is their only boundary. On Claude Code that fallback's result is refused, as a reviewer that ran without its guard. Codex runs `PreToolUse` hooks, but one that fails, times out, or returns output Codex does not support lets the call through, and one that is not managed runs only once the user trusts it, so a guard there would hold only while it runs; reviewers start under it only on a runtime that blocks the call when its hook fails, as Claude Code's reviewer agent does (the fail-closed decision in [Design](design.md#decisions)).
- **Inline reviewers.** An inline reviewer is the orchestrating session itself, so it keeps that session's tools, permissions, instruction files, and context: no hook confines what it reads, writes, or runs, and hostile content it reads reaches a session that can do whatever that session is allowed. Each role also sees the roles before it in its context. The seal catches a changed run file, but not one rewritten together with the digests in `run.json`, and the source snapshot is not hashed again between roles, because hashing a large one takes minutes. Run inline reviews from a directory outside the checkout, in a session allowed nothing beyond what the pipeline's commands need. The skills' own grants hold to that: `review-prs` and `review-document` pre-approve `review_pipeline.py` and `review_source.py` by name, and `review-document` its `review_document.py`, each pattern ending at the script's closing quote, because Claude Code normalizes no path in a shell grant and a pattern ending in the folder would also approve every other `ejryan89-code-review-core` script, such as `review_config.py write`, and any `..` path out of it. Validation fails a grant of a sibling skill's folder, and any pattern whose `*` continues a path, such as another skill's own `scripts/*`, which would approve these scripts through `scripts/../../` in that skill's turn ("Granting tools" in [Adding a skill](adding-a-skill.md#granting-tools)), and `advance` refuses a batch file dated after the pipeline's own today or one that would move a watermark past it, so a batch file cannot set a watermark no merged pull request passes.
- **The guard's failure on an older Claude Code.** The guard's hook declares `onFailure: "block"`, so a guard that cannot start, as when no Python is on the hook's `PATH`, that the machine slows past its timeout, such as a temporary directory or profile folder on a network share that stops answering, or that exits with a status other than 0 or 2 denies the call, as a guard that fails inside Python, a missing deployed script included, already did. A Claude Code older than its floor in [Dependency updates](dependency-updates.md#runtime-tool-floors) ignores the setting and lets that one call through; `python deploy.py check` reports such a Claude Code as `OUTDATED`. On Windows, the first releases that honor the setting still let a call through when Git for Windows is not installed, because the hook names no shell, until a later release made such a hook block; the deployer and every skill need Git, so that takes removing it after deploying.
- **The claim's proof.** A role's read log is a file in its run folder, so it shows that the guard claimed the role, not that it held every call: a reviewer that ran with no guard could create the log itself, and a claim from an earlier attempt at the role still counts for its rerun. The refusal catches hooks that never ran, not a reviewer that forges a claim.
- **The source read's proof.** A role held to a source read is judged by what the guard logged: that its attempt opened a file of the snapshot, not that it read the file its profile names or read it with care. A reviewer that `check` set aside is denied every call once `check` writes `run.json` naming its retry's prompt, but a read it makes after `check` takes the mark of its log and before that write is credited to its retry, since the log does not tell attempts apart past the mark. A Grep whose path is one file of the snapshot is logged as a read of that file, whether or not it matched, so it satisfies the hold as a Read does; a search of a folder and a Glob do not. A read the guard leaves uncounted, such as an append cut short or a path no JSON string can hold, is no read, so it can only refuse a result, never pass one.
- **The guard's agent ID.** The guard tells parallel reviewers apart by the `agent_id` Claude Code puts in a subagent's hook event, a common input field the [hooks page](https://code.claude.com/docs/en/hooks) documents as the identifier of the subagent or teammate the hook fires in. Without it, every guarded call is denied and reviews fail visibly.
- **The same user.** Run folders live in the per-user temporary directory, each made owner only under a name no other account can take first, and authentication tokens stay available to reviewer hosts, so a process running as the user is trusted. The guard's claims lie in a folder named with the user's id, in the runtime directory `XDG_RUNTIME_DIR` names where `private_folder` finds it the user's own, as the XDG Base Directory specification requires, or else the temporary directory, that the guard finds the user's alone before every read and write of a claim, denying the call when it is not, as when another local account made it first where the temporary directory is shared, as Linux's /tmp is with `TMPDIR` unset. The guard makes each claim whole through a hard link, and never through an empty file it fills afterwards, which a parallel read would take for an unreadable claim, so a claims folder whose file system has no hard links, such as FAT, exFAT, or some network shares, denies every first read, naming that and the remedy: a runtime or temporary directory on a file system with them. The remedy is named only for the errnos `atomic_file.NO_HARD_LINK_ERRNOS` lists, which those file systems give; a file system that refuses the link with any other errno denies the read naming the error alone. The Copilot CLI host's stamp, for one, does not see a change that keeps a file's size and modification time, which takes setting the time back or a writer still holding the file open when the host lists its folder.

## Formats

These tables are the single statement of every structured file the suite keeps between operations or takes from a reviewer, `review-insights`' report and the synthesis files beside it included. The report is stated here rather than in a document of its own because it is durable user data like the records and the flag store: this section's tables are what a release compares to decide whether a change needs an upgrade note, and this suite of checks already holds them. Each format names the function that validates it, and `tests/code-review/test_format_contract.py` fails when a table and that function disagree on the suite's fixtures. The adapter result, which a repository's entrypoint reviewer writes and the core assembles from specialist results, is stated instead by `skills/ejryan89-code-review-core/references/review-adapter.schema.json`, because an entrypoint's author reads that file; the same suite checks its fields, types, listed values, and string and number limits against `validate_adapter_result` in `review_records.py`, and a field that validator also checks against the request or the other findings says so in its `description`. Beside it, `skills/ejryan89-code-review-core/references/fixtures/adapter-result.json` is a result that validator accepts, an example for an entrypoint's author to start from. A file one operation writes and reads before it ends, such as a run's `run.json`, plan, prompts, and work files, the batch file, and the tracker input, is not stated here: the script that writes it is the only reader. Every step after `prepare` still reads a run's `run.json` field by field through the typed-field reader below, so a damaged or hand-edited one fails that step's `FAILED` line naming the first wrong field from `run`, as in `run.roles[1].model must be a non-empty string or null, found integer 5`, before anything acts on it; a run prepared before an optional field was recorded loads without it. How to write and use each file is in [Code-review operations](code-review-operations.md).

How to read a table:

- **Type** is a JSON type, or several joined by `or`. `any` means the reader does not check the field.
- **Required** is `yes` (always present), `no` (may be absent), `with X` (may be absent only together with `X`), or `when ...` (required in the case it names, and may be absent otherwise).
- **One of** in a field's meaning lists every value it may have, besides `null` when its type allows null.
- A validated object rejects any field its table does not list. A field whose meaning says what it is keyed by is an object of named entries rather than of fixed fields.
- Paths are repository-relative POSIX paths: no leading `/`, no `\`, and no `..` part. Absolute paths take the platform's form: drive-letter paths on Windows, and elsewhere POSIX paths from one leading `/`, neither a filesystem root. Hashes are lowercase hexadecimal, 40 or 64 characters for a commit, 64 for SHA-256.
- The validators in `ejryan89-code-review-core` and `validate_tracker_record` in `update_pr_dashboard.py`, which together hold every format before the [Insights report](#insights-report), read a field's type through the one typed-field reader, `typed_fields.py` in ejryan89-skill-core, by these kinds: `string` (not blank, unless its meaning allows an empty one), `repository_path` (a repository file's path as git names it: any string but an empty one, a blank one included, which these fields are read as, whatever their tables' type says: a finding's `path` in a specialist result, an adapter result, and a record; the keys of a record's `review.patches`, `review.coverage.unreviewed_files`, and `review.adapter.source_hashes`; a record's `review.coverage.unavailable_sources` and `review.coverage.uncovered_files`, and a run's `uncovered_files`; the source snapshot manifest's paths and extracted-document keys; and `fixture-pull.threads[].path`), `integer` (never `true` or a float such as `1.0`), `number` (finite), `boolean`, `hex_digest` (the hashes above), `one_of` (the values **One of** lists), `array`, `json_object` (with the fields its table lists), `optional` (a type that allows `null`), and `either` (several types joined by `or`). A value of another kind is refused as `<path> must be <expected>, found <what it is>`, the path starting with the format's name from its table's heading, as in `config.repositories.owner/repo.reviewer.id`. `review-insights` checks the types in the insights report and the synthesis result, with messages of its own.

### Configuration

The code-review configuration file, validated by `validate_config` in `review_config.py` whenever it is read or written.

#### Configuration (`config`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `schema_version` | integer | yes | One of `1`. |
| `default_repository_set` | string | yes | The set an operation uses when no repositories or set are named and `operation_repository_sets` gives it none. Names a key of `repository_sets`. |
| `repository_sets` | object | yes | Keyed by set name (a letter or digit, then letters, digits, `_`, `.`, or `-`). Each value is a non-empty array of distinct `owner/repo` identities, each of which needs an entry in `repositories`. At least one set. |
| `repositories` | object | yes | Keyed by `owner/repo` identity, matched ignoring case; each value is a [repository](#repository-configrepositoriesrepository). Every repository a set names needs an entry. |
| `archive_root` | string | yes | Absolute path of the review archive. Not a drive root, and not inside a skills directory (this suite's own, `~/.claude/skills`, or `~/.agents/skills`), since a file left there makes the deployer see a skill as modified. |
| `local_mirror_root` | string or null | no | Absolute path of a second archive that each record is committed to before the archive; the two must hold the same latest version of a pull request. Not inside a skills directory, as for `archive_root`. Null or absent for none. |
| `language_guidance_root` | string or null | no | Absolute path of a folder holding a [language map](#language-map-language-map) and its guidance files, whose languages generic-scope reviews apply beside the suite's. It may hold no NUL, and may not be, hold, or lie in the run, the review archive, or `local_mirror_root`, which `prepare` checks before it writes anything of the pull request. Read whole at each generic-scope `prepare`, every guidance file with its map, which fails when its map cannot be read, names a language the suite ships, or names a guidance file that cannot be read, is not a regular file of the folder within its bound, or is not UTF-8, or whose languages with the suite's come to more than 48 KiB, whichever files the pull request changes. Null or absent for none. |
| `summary_root` | string | yes | Absolute path where `review-insights` writes its reports. Not inside a skills directory, as for `archive_root`. |
| `dashboard_file` | string | yes | Absolute path of the Markdown file whose marked section `update-pr-dashboard` owns. Not inside a skills directory, as for `archive_root`. |
| `github_login` | string or null | no | The user's GitHub login for the tracker. Null or absent uses the account `gh` is signed in as. |
| `runtime` | string | no | One of `auto`, `claude-code`, `codex`, or `copilot-cli`. The runtime that starts reviewers; defaults to `auto`. |
| `verdict_policy` | object | no | When findings request changes; see [verdict policy](#verdict-policy-configverdict_policy). |
| `operation_repository_sets` | object | no | Keyed by operation (`review-prs`, `update-pr-dashboard`, or `review-insights`). Each value names a key of `repository_sets`: the operation's own default set. |
| `reviewer_effort` | string or null | no | One of `low`, `medium`, `high`, `xhigh`, or `max`. Reasoning effort for reviewers the Workflow tool starts, the native reviewer subagents Claude Code and Codex start, and the Copilot CLI host; null or absent keeps the session's effort. |
| `reviewer_model` | string or null | no | One of `sonnet`, `opus`, `haiku`, `fable`, or `inherit`. The model of every reviewer whose specialist names none, where a reviewer starts on a model alias; null, absent, or `inherit` keeps the session's model. A specialist's own `model` wins. |
| `re_review_scope` | object | no | When an `auto` re-review reviews in full; see [re-review scope](#re-review-scope-configre_review_scope). |
| `unread_source_lines` | integer | no | A report notes each reviewer whose record shows it read no file of the source snapshot, whatever it searched, when the pull request changes more than this many lines. Positive; defaults to `200`. The note changes no verdict. |
| `model_names` | object | no | Keyed by a model identifier reviewers report, a trimmed single line of at most 200 characters. Each value is the non-empty single-line name of at most 100 characters that a report's Reviewers table shows instead. |
| `dashboard` | object | no | How the tracker section is marked and shown; see [dashboard](#dashboard-configdashboard). |

#### Repository (`config.repositories.<repository>`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `reviewer` | object | yes | Who reviews the repository; see [reviewer](#reviewer-configrepositoriesrepositoryreviewer). |
| `checkout_path` | string or null | when the reviewer's `scope` is `repository` | Absolute path of a local clone, from which the reviewer's files are read at the trusted commit. |
| `snapshot_exclude` | array | no | Glob patterns of head files to leave out of the source snapshot, at most 100 distinct ones ignoring case, each 1 to 200 characters with no backslash, control character, line separator, or empty, `.`, or `..` segment. Each matches a whole path relative to the repository root, ignoring case: `*`, `?`, and `[...]` within one segment, and a `**` segment any number of segments, none included. A matching file is a `configured` exclusion on every route. Defaults to `[]`. |
| `unreviewed_suffixes` | array | no | File-name suffixes of binary file types the review does not read, beside the [shipped ones](#source-snapshot-requestsource_snapshot): at most 100 distinct ones, each at most 32 characters, lowercase, a dot and then one or more parts joined by dots, each part a letter or digit followed by letters, digits, `_`, `+`, or `-`, such as `.nupkg` or `.tar.lz`. A changed file the snapshot finds binary whose name ends in one, ignoring case, is an unreviewed file rather than an unavailable source. Defaults to `[]`. |
| `batch_size` | integer or null | no | The most of the repository's eligible pull requests one batch run reviews, at least 1: the oldest, merged ones by merge date first, and the rest are deferred to the next run. Null or absent sets no bound. |

#### Reviewer (`config.repositories.<repository>.reviewer`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `id` | string | yes | A slug: a lowercase letter or digit, then up to 63 lowercase letters, digits, or `-`. `generic` for the generic scope. |
| `protocol_version` | integer | yes | One of `1`. |
| `scope` | string | no | One of `generic` or `repository`; defaults to `repository`. `generic` is the suite's own reviewer and allows none of the fields below except as null. |
| `trusted_ref` | string or null | when `reviewer_root` is set | The ref the reviewer's files are read at, instead of the pull request's base commit, in the checkout they are read from: `reviewer_root` when set, else `checkout_path`. It is a full ref under `refs/heads/`, `refs/tags/`, or `refs/remotes/`, such as `refs/heads/main`, written without revision syntax (`~`, `^`, `:`, `@{`, whitespace, `..`) and accepted by `git check-ref-format`; a short name, a commit's object name, and every `refs/pull/` ref are refused. When the ref is read, git resolves it, following a symbolic ref, and a full name outside those namespaces, such as a branch that is a symbolic ref to `refs/pull/42/head`, is refused too, as is a ref that resolves to the reviewed head. Loading the configuration refuses a spelling outside the namespaces or with revision syntax; `review_config.py validate` and `write` also refuse a name `git check-ref-format` does not accept, and, with a `reviewer_root`, one git resolves outside the namespaces there. A review, `inspect-reviewer`, and `validate-reviewer`, whose `--ref` is held to the same rule, judge the whole rule again in the checkout they read it in. A `skill` it lacks fails the pull request; without a trusted ref, a `skill` the base lacks is read from the default branch's tip, or the suite's generic reviewer runs when the tip lacks it too. |
| `manifest_path` | string or null | when the scope is `repository` and `skill` is not set | A [reviewer manifest](#entrypoint-manifest-entrypoint-manifest) committed to the repository, as a path in it. Cannot be combined with `skill` or `manifest`. |
| `skill` | string or null | when the scope is `repository` and `manifest_path` is not set | The repository's own review skill or agent file, as a path in it, run as one entrypoint reviewer. |
| `reviewer_root` | string or null | no | Absolute path of another local Git checkout, at its top folder, that the reviewer's `skill`, `manifest_path`, profiles, and resources are read from at `trusted_ref`, which it requires, instead of `checkout_path`. Not allowed with the generic scope. It is a trimmed single line, the rule a run's and a record's `source_root` is read by, so loading the configuration refuses a path that ends in whitespace or holds a line break, such as U+2028, naming that rule. `review_config.py validate` and `write` refuse a path that is missing, not a folder, not a Git checkout's top folder, or whose `trusted_ref` resolves to no commit there, and a review refuses the same when it starts. |
| `manifest` | string or boolean or null | no | With `skill`: a [specialists manifest](#specialists-manifest-specialists-manifest) kept outside the repository, as an absolute path, or `true` for `reviewers/<owner>/<repo>/manifest.json` beside the configuration file. Its condition scripts are read from its folder, so `review_config.py validate` and `write`, a review, `inspect-reviewer`, and `validate-reviewer` refuse, naming the path, a manifest whose folder, once links are resolved, lies inside `checkout_path`, inside any working tree of the same repository, or inside a repository nested in such a working tree, such as a submodule or an untracked clone. The check compares the common Git directory `git rev-parse --git-common-dir` names for the checkout with that of each repository enclosing the folder, walking outward from the nearest until git finds none. A `checkout_path` not yet there is compared by path alone until the review reads it. |

#### Verdict policy (`config.verdict_policy`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `request_changes_for` | array | no | The severities of which one open finding requests changes: a non-empty array of `MUST_FIX`, `SHOULD_FIX`, and `SUGGESTION`. Defaults to `["MUST_FIX"]`. |
| `should_fix_threshold` | integer | no | Changes are also requested when at least this many `SHOULD_FIX` findings are open. Positive; defaults to `3`. |

#### Re-review scope (`config.re_review_scope`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `full_share` | number | no | Review in full when at least this share of the pull request's changed lines changed since the last review. Above 0 and at most 1; defaults to `0.5`. |
| `full_lines` | integer | no | Review in full when at least this many changed lines changed since the last review. Positive; defaults to `1000`. |

#### Dashboard (`config.dashboard`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `start_marker` | string | no | The line that opens the owned section, matched only as a whole line: a dashboard line holding the marker and nothing else but its line ending, or a byte order mark before it on the first line, so text holding the marker inside a longer line, such as a title, is never a boundary. A trimmed, non-empty single line; defaults to `<!-- code-review-pr-tracker:start -->`. |
| `end_marker` | string | no | The line that closes it, matched as `start_marker` is and different from it; defaults to `<!-- code-review-pr-tracker:end -->`. An update whose rendered section would hold a line equal to either marker is refused before the dashboard is written. |
| `status_overrides` | object | no | Keyed by `owner/repo#number`, the number at most ten digits with no leading zero. A key whose owner and name hold only letters, digits, `_`, `.`, and `-` loads even when its repository is no identity, so a key an earlier release wrote still loads; `update-pr-dashboard` names such a key on each update, matches no pull request with it, lists and clears it, and sets only a key whose repository is an identity. Keys that differ only in letter case all load; `update-pr-dashboard` pins no row with any of them, since which status is meant cannot be told, names each on each update and in its listing, and clears them together. Each value is a non-empty status shown for that pull request as a section heading: its words one space apart, each word's first letter capitalized. Two statuses are one, sharing a section headed as the first of them in row order, exactly when their headings are the same ignoring case, so spacing, case, and a first letter that capitalizes alike, such as `ı` and `i`, do not tell them apart. A status may not be a computed one (`to review`, `awaiting response`, `my prs`, `my pull requests`, `drafts`, `missing`, `current`, `stale`, or `incomplete`), compared the same way. |
| `author_names` | object | no | Keyed by GitHub login, unique ignoring case. Each value is the non-empty single-line name the Requestor column shows instead of the author's profile name. |
| `ignored_repositories` | array | no | At most 1000 distinct entries, ignoring case, each an `owner/repo` identity or a pattern of one using `*` (any run of characters) and `?` (any one character), whose owner and name are matched separately, ignoring case. `update-pr-dashboard`'s `collect` never names a repository an entry matches as untracked. An entry a repository of any set matches is refused, so no repository is both tracked and ignored. |

### Reviewer manifests

A repository reviewer's manifest, validated by `validate_adapter_manifest` in `review_runtime.py` when a review loads it. Every file a manifest names is a path in the repository, except a specialist's `profile` given as `suite:<name>`, a profile the suite ships; no list names a file twice and no file has two roles. In a specialists manifest a file has one role, because each role is read from its own commit: a top-level resource, a specialist's profile, a specialist's own resource (a guideline, read from the pull request's base when it has it), or a condition's script. Several specialists may name the same profile or the same guideline, and several conditions the same script, but no list names a file twice and no file has two roles; a manifest that breaks either is refused with `Adapter declares a file more than once`. That reference is a name from a fixed catalogue (`SUITE_PROFILES` in `review_runtime.py`), never a path, so a manifest cannot reach another file of the suite or anything outside it through one, and an unknown name fails the manifest. It changes nothing a pull request's author can reach: the manifest itself still comes only from a trusted commit or the configured local manifest. `materialization.json` at the top of the reviewer's files is reserved in both schemas, in any case, because materialization writes its own record there and a file system that ignores case would let the record replace a file such as `Materialization.json`. A manifest that names it, as an entrypoint, resource, agent profile, specialist profile or resource, or condition script, is refused with `Adapter declares a reserved path`, and nothing is materialized. The same name below the top, such as `references/materialization.json`, is allowed.

#### Entrypoint manifest (`entrypoint-manifest`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `schema_version` | integer | yes | One of `1`. |
| `id` | string | yes | A slug, as for a configured reviewer. |
| `protocol_version` | integer | yes | One of `1`. |
| `supports` | array | yes | The review modes it handles: a non-empty array of distinct `initial` and `re-review`. |
| `required_capabilities` | array | yes | Distinct non-empty capability names the runtime must offer: Claude Code and Codex offer `agent-delegation`, `read-diff`, and `write-result`, and Copilot CLI offers `isolated-added-root`, `read-diff`, and `write-result`. An inline review offers only `read-diff` and `write-result`. |
| `entrypoint` | string | yes | The reviewer's instructions. |
| `resources` | array | yes | Further files the reviewer may read. |
| `agent_profiles` | array | yes | Agent files the reviewer may start. |

#### Specialists manifest (`specialists-manifest`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `schema_version` | integer | yes | One of `2`. |
| `id` | string | yes | A slug. |
| `protocol_version` | integer | yes | One of `1`. |
| `kind` | string | yes | One of `specialists`. |
| `supports` | array | yes | As in an entrypoint manifest. |
| `required_capabilities` | array | yes | As in an entrypoint manifest. Listing `agent-delegation` has the specialists run only as subagents; without it they also run inline, as they do on Copilot CLI. |
| `resources` | array | yes | Distinct files any specialist may read. |
| `specialists` | array | yes | The specialists, at least one. |
| `conditions` | object | yes | Keyed by condition name, a slug; each value is a [condition](#condition-specialists-manifestconditionscondition). May be empty. |
| `uncovered` | string | no | One of `review` or `ignore`. What happens to changed files no specialist matches when some do, even if every matching specialist's condition is closed: `review`, the default, gives them to the generic reviewer, and `ignore` gives them to no generic reviewer, except the files a `design_pass` gives it, and lists in the record those no specialist that shares its files reviews on an open condition, which are left unreviewed. Files matched only by closed-condition specialists stay skipped; a specialist that shares its files matches none for this. When no specialist matches at all, the generic reviewer reviews the whole change regardless of this setting. |
| `finding_categories` | array | no | Distinct one-line names (matched without regard to case) of at most 60 characters, without backticks, quotes, or pipes; at least one. When given, every role names one per finding as its `category`, which the record keeps; without it, a finding's category is its specialist's `category`. |
| `fallback_finding_category` | string | no | A name that `finding_categories` lists, such as Other: the category reviewers are told to use only when no other fits. A finding must still name a listed category. |
| `design_pass` | object or null | no | Gives the generic reviewer, beside whoever else reviews them, the changed files the pull request adds that it selects, for a design and ownership review of each new type, as the table below gives it. A design file reaches the generic reviewer even when the specialist that matches it is skipped by a closed condition, and even when `uncovered` is `ignore`, since the manifest asked for the pass; a specialist that reviews it keeps every prior finding and comment in it. Null or absent: none. An entrypoint manifest has no generic reviewer, so it is refused there as an unknown field. |
| `language_guidance` | array or null | no | At least one, when given: distinct `suite:<name>` references to languages the suite's [language map](#language-map-language-map) names (`suite:typescript`, `suite:python`, `suite:csharp`), whose guidance each of the manifest's reviewers is given for the files it reviews that the language matches. A name is looked up in that catalogue, never read as a path, and a configured folder's language is never one. Null or absent: none, whatever the files. An entrypoint manifest has no such reviewers, so it is refused there as an unknown field. |

#### Design pass (`specialists-manifest.design_pass`)

A design file is a changed file whose diff block adds it, naming no old file or copying it from another, which the change keeps, as git's diff without copy detection gives a copied file as an added one, so a modified or renamed file never is one, and whose path `include` matches and `exclude` does not, both searched as a specialist's are. The generic reviewer's prompt names the run's `<role>.design-files.txt` as `DESIGN_FILES_LIST` and adds one fixed paragraph asking for a design and ownership review of those files, in no words the author wrote. `validate-reviewer` prints `DESIGN files=<n>` for how many the pull adds.

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `include` | array | yes | Non-empty Python regular expressions searched against each added file's path; the file is a design file when one matches. |
| `exclude` | array | no | Regular expressions for added files to leave out even when included, such as tests. Absent: none. |

#### Specialist (`specialists-manifest.specialists[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `id` | string | yes | A slug, unique in the manifest and not `generic-review`. |
| `category` | string | yes | The category of its findings. Not blank. |
| `profile` | string | yes | Its agent file: a repository path, or `suite:<name>` for a profile the suite ships (`suite:design-review`), read from `ejryan89-code-review-core`'s deployed references and recorded in `adapter.source_hashes` under that reference. |
| `include` | array | yes | Non-empty Python regular expressions searched against changed paths; the specialist runs when one matches a changed file. A renamed file is matched by its old path and its new one, and a specialist either path matches, and does not exclude, reviews it. |
| `exclude` | array | yes | Regular expressions for changed paths it skips even when included. |
| `resources` | array | yes | Its guideline files, read from the pull request's base commit when that commit has them. |
| `when` | string or null | yes | A key of `conditions` that must hold for it to run, or null to run whenever files match. |
| `model` | string or null | no | One of `inherit`, `sonnet`, `opus`, `haiku`, or `fable`. Its reviewer's model, over its profile's; `inherit` uses the session's; null or absent keeps the profile's, else the configuration's `reviewer_model`, else the session's. |
| `shares_files` | boolean or null | no | True has it review its matched files beside whoever else reviews them: its matches take no file from the generic reviewer, skip none when its condition is closed, and own no prior finding or comment. False, null, or absent: its matches are its own, as without it. |
| `reads_source` | boolean or null | no | True holds it to a source read: its profile cannot conclude from the diff alone, so where the reviewer guard counts reads, `check` and `finalize` refuse a result whose attempt read no file of the source snapshot, and its prompt says so. Not held when it only gives dispositions, or when the configuration's `snapshot_exclude` leaves out every file it reviews; a file left out for what the pull request changes, such as its size or kind, holds it as a file the snapshot holds does. Review-document's design reviewer and the generic reviewer are not held: each reads the source only to prove a finding it raises, so a review that raises none may conclude from the diff. False, null, or absent: not held, as without it. |
| `effort` | string or null | no | One of `low`, `medium`, `high`, `xhigh`, or `max`. Its reviewer's reasoning effort when the Workflow tool or a Claude Code or Codex native subagent starts it, over the configuration's `reviewer_effort`; null or absent keeps the configuration's `reviewer_effort`, else the session's effort. |
| `size_effort` | object or null | no | The effort to use for a large change, as the table below gives it. The role starts at the higher of its `effort` and the effort it would start at without it (the specialist's `effort`, else the configuration's `reviewer_effort`), so it never lowers either. With neither, the role starts at the session's effort, which no setting ranks, so the size effort is left out and `prepare` and `validate-reviewer` print a `NOTE` saying so. The generic reviewer has no size effort. Null or absent: none. |
| `title_types` | array or null | no | Conventional-commit types, each once, from `build`, `chore`, `ci`, `docs`, `feat`, `fix`, `perf`, `refactor`, `revert`, `style`, and `test`. The specialist runs only when the pull request's title opens with one of them, as well as when its paths match: the title's type is its lowercase letters before an optional `(scope)`, an optional `!`, a colon, and a space, read by position with no pattern, so `fix(core)!: ...` is `fix` and `Fix: ...`, `fixup: ...`, and `fix:...` are not. It needs `shares_files` true, since the author writes the title. Null or absent: no title route. |
| `inputs` | array or null | no | The pull-request texts it is given, each once, from `description`, `comments`, and `closing-issues`; an empty list gives none. One left out is not named in its prompt and, where the reviewer guard runs, cannot be read in the run. Leaving out `comments` needs `shares_files` true, so the comments go to another reviewer. Null or absent: `description` and `comments`. |

#### Size effort (`specialists-manifest.specialists[].size_effort`)

At least one of `added_lines` and `new_file_lines` is given. The files counted are the role's own, never the whole
change, and on a re-review those changed since the last review. A file whose patch GitHub's files API leaves out
counts the `additions` the listing gives for it. Where the listing gives none, a threshold the file could pass
(`added_lines` for any file, `new_file_lines` for a new one) cannot be judged. Unless the counted lines already pass a
threshold, the size effort then applies, failing closed, and `prepare` prints a `NOTE` naming the files. A copied
file, which GitHub's files API lists, is a new file whose diff counts the lines it adds against its source rather than
the lines it holds, so neither threshold can be judged by it either, and the `NOTE` names it as a copy.

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `effort` | string | yes | One of `low`, `medium`, `high`, `xhigh`, or `max`, above the specialist's own `effort` when it has one. |
| `added_lines` | integer | no | From 1 to 1000000. The size effort applies when the role's files add more lines in all than this. |
| `new_file_lines` | integer | no | From 1 to 1000000. The size effort applies when one of the role's files is a new file adding more lines than this. |

#### Language map (`language-map`)

The `languages.json` of the suite's `references/languages/` folder, and of a configured `language_guidance_root`, read by `review_languages.py` at each `prepare` that may apply it and refused whole when it does not hold this shape. Its guidance files sit beside it. Every bound counts a file's bytes: the map is at most 64 KiB, read as UTF-8 with an optional byte-order mark; each guidance file at most 16 KiB of UTF-8; and every language the suite and a configured folder hold together at most 48 KiB, the most one reviewer is given, so a folder whose languages come to more is refused when it is read, never when a pull request selects them. The map and each guidance file must be regular files of the folder with every link followed, examined before anything opens them, and each is read from the file examined, opened without waiting. Every guidance file is read, once and whole, when the map is, and must be UTF-8; two languages may not name one file, a link or a hard link to it included. A guidance file's embedded text is its bytes decoded as UTF-8, a leading byte-order mark and the blank lines around it left out; its hash is the bytes'.

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `schema_version` | integer | yes | One of `1`. |
| `languages` | object | yes | At most 100 languages, in the order prompts embed them, keyed by name: lower-case letters, digits, and hyphens, starting with a letter, at most 40 characters. A configured folder's may not name one the suite ships. Each value is a [language](#language-language-maplanguagesname). |

#### Language (`language-map.languages.<name>`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `guidance` | string | yes | Its guidance file, a `.md` file of the map's own folder named by one lower-case segment of at most 64 characters before `.md`, never a path, which the folder must hold, and which no other language of the map names, a link to the same file included. |
| `include` | array | yes | Non-empty, at most 100 regular expressions; a changed file whose path, or a renamed file's earlier path, one of them matches is given the language. |
| `exclude` | array | no | At most 100 regular expressions; a file one of them matches by that path is not given it. Absent: none. |

#### Condition (`specialists-manifest.conditions.<condition>`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `script` | string | yes | A script beside the manifest, run as `python <script> --source-root <snapshot>`, with the pull request's unified diff named in the environment variable `CODE_REVIEW_DIFF_FILE` and a file it may write in `CODE_REVIEW_CONDITION_OUTPUT`. Exit code 0 runs the specialists that name it, 1 skips them, and anything else fails the review. When it exits 0 having written that file, each specialist it opened is given it as `CONDITION_FILE`. |
| `reads` | array | no | The snapshot paths the script opens besides the changed files: at most 100 glob patterns, distinct ignoring case, each 1 to 200 characters, repository-relative, without a backslash, a control character, a line separator, or an empty, `.`, or `..` segment, matched as a repository's `snapshot_exclude` is. When every condition a review runs declares it, the checkout route's snapshot stays lazy and also holds the paths they match that `snapshot_exclude` does not, and the script reads no other; without it, the snapshot is written whole. May be empty. |

A condition must finish within `CONDITION_TIMEOUT_SECONDS` in `review_specialists.py`. A script that exceeds that
deadline is killed and waited for, and fails the review with `Condition script timed out: <script>` before any
reviewer plan is written. A refused `prepare` leaves no published run. A script reads no stdin, and its output goes
to files, of which at most `CONDITION_OUTPUT_BYTES` a stream is kept for a failure's detail, which ends by naming
how many bytes past that were cut. It runs in a process tree, a Windows job object or elsewhere a process group, so every process it
started, but for one that leaves a process group by starting a session or group of its own, is ended when it exits or
is killed, and none holds the review waiting. It writes its file in a throwaway folder, which is removed,
with anything a condition left there, before the plan writes anything. Only the file of a condition that opened is
read: an empty file is no file, and anything at its name but a regular file fails the review with `Condition output is
not a regular file: <condition>.txt`. What a closed condition leaves there is never read. Each specialist the condition opened is given at
most the file's first `CONDITION_FILE_BYTES` (in `review_specialists.py`), stopping before a character the bound
splits, as its own `CONDITION_FILE`.

### Adapter request

The request a reviewer is given, as `build_adapter_request` in `review_runtime.py` writes it. No validator reads it back: reviewers read it, and the core checks a result against it.

#### Request (`request`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `protocol_version` | integer | yes | One of `1`. |
| `mode` | string | yes | One of `initial` or `re-review`. |
| `repository` | string | yes | The `owner/repo` identity, lowercase. |
| `pull_number` | integer | yes | The pull request's number. |
| `pull_request` | object | yes | The pull request reviewed. |
| `diff_path` | string | yes | Absolute path of the pull request's diff. |
| `source_snapshot` | object | yes | The hash-verified snapshot of the head commit. |
| `prior_findings` | array | yes | The findings a re-review must give a disposition for; empty for an initial review. |
| `github_comments` | array | yes | The open review comments a person started, each needing a disposition. |
| `coverage` | object | yes | Changed files reviewers see only as diff. |

#### Request pull request (`request.pull_request`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `title` | string | yes | Its title. |
| `url` | string | yes | Its web address. |
| `base_ref` | string | yes | The branch it merges into. |
| `base_sha` | string | yes | The base commit. |
| `head_sha` | string | yes | The head commit reviewed. |
| `head_ref` | string | no | Its head branch, when known. |
| `body_file` | string | with `body_characters` | Absolute path of the run's `pull-request-body.md`, which holds the part of its description reviewers are given, the first 24,000 characters, each lone surrogate replaced by U+FFFD. `prepare` always writes it. |
| `body_characters` | integer | with `body_file` | The full length of its description, in characters. |
| `body_given` | integer | with `body_file` | How many of those characters `body_file` holds: the smaller of `body_characters` and 24,000. |
| `closing_issues` | object | no | The issues GitHub links as closed by the pull request, when a specialist's `inputs` name `closing-issues`. |
| `ci` | object | no | The head's check runs, for a reviewer of specialists and the generic reviewer; a repository's entrypoint reviewer is given none, since its protocol names no such input, and a fixture without `check_runs` none. |

#### Request CI results (`request.pull_request.ci`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `file` | string | yes | Absolute path of the run's `ci-results.json`, which holds the account below and, for each of the first 10 failing runs, its output's `title` (cut to 200 characters) and `summary` (cut to 2,000, as `summary_lines`, split as a closing issue's body is), and up to 20 of its failure-level annotations, of the first 50 GitHub lists, each with its `path`, `line`, `title`, and `message_lines` (cut to 500 characters), with `annotations_total`, how many the run has, `annotations_read`, how many were read, and `failures_total`, how many of those were failures, so a cut list says so, or with `annotations_unread`, why its annotations could not be read, GitHub refusing the read or the reader refusing the page it gave, which keeps the run among the failing runs; each text says whether it was cut, and each lone surrogate is replaced by U+FFFD. Every role may read it. |
| `state` | string | yes | One of `failing`, `passing`, `pending`, `none`, or `unread`: a run failed; every run finished and none failed; none failed but one had not finished or was cancelled; the head has no check run; or the listing failed, or GitHub listed runs past the one page read and none on it failed. Never `passing` unless every run was read and finished. |
| `total` | integer | yes | How many check runs GitHub counts at the head, its latest run of each check. |
| `read` | integer | yes | How many of them the review read: GitHub's first page, at most 100. At most `total`. |
| `failing` | array | yes | Each run read whose conclusion is `failure`, `timed_out`, `action_required`, or `startup_failure`, in GitHub's order. Empty unless `state` is `failing`. A cancelled run is not one: most are superseded by a later push's run, so it counts as not finished. |
| `pending` | array | yes | The names of the runs read that had not finished: still queued or running, or completed with no conclusion or with `stale`, which GitHub sets on a run it left incomplete for 14 days. Each cut to 200 characters, and `(blank name)` when what is left is blank. |
| `cancelled` | array | yes | The names of the runs read that were cancelled, each cut to 200 characters. |
| `reason` | string | no | Why the runs were not all read: GitHub's error for the listing, or that runs were listed past the page read. Present only when `state` is `unread`, as the record's is. |

#### Record CI results (`record.pull_request.ci`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `state` | string | yes | One of `failing`, `passing`, `pending`, `none`, or `unread`: a run failed; every run finished and none failed; none failed but one had not finished or was cancelled; the head has no check run; or the listing failed, or GitHub listed runs past the one page read and none on it failed. Never `passing` unless every run was read and finished. |
| `total` | integer | yes | How many check runs GitHub counts at the head, its latest run of each check. |
| `read` | integer | yes | How many of them the review read: GitHub's first page, at most 100. At most `total`. |
| `failing` | array | yes | Each run read whose conclusion is `failure`, `timed_out`, `action_required`, or `startup_failure`, in GitHub's order. Empty unless `state` is `failing`. A cancelled run is not one: most are superseded by a later push's run, so it counts as not finished. |
| `pending` | array | yes | The names of the runs read that had not finished: still queued or running, or completed with no conclusion or with `stale`, which GitHub sets on a run it left incomplete for 14 days. Each cut to 200 characters, and `(blank name)` when what is left is blank. |
| `cancelled` | array | yes | The names of the runs read that were cancelled, each cut to 200 characters. |
| `reason` | string | when `state` is `unread` | Why the runs were not all read: GitHub's error for the listing, or that runs were listed past the page read. |

#### Failing check run (`request.pull_request.ci.failing[]`, `record.pull_request.ci.failing[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `id` | string | yes | `K1`, `K2`, and so on, its place among the failing runs, by which reviewers account for it. |
| `name` | string | yes | Its name as CI reported it, cut to 200 characters; `(blank name)` when its first 200 characters are whitespace. Not empty. |
| `conclusion` | string | yes | One of `failure`, `timed_out`, `action_required`, or `startup_failure`. |
| `url` | string or null | yes | Its page on GitHub, or null when GitHub gives none. |

#### Request closing issues (`request.pull_request.closing_issues`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `file` | string | yes | Absolute path of the run's `closing-issues.json`, which holds the first 10 issues as indented JSON: each one's `repository`, `number`, and `state`, and an issue of the reviewed repository's `title` whole and its body cut to its first 24,000 characters as `body_lines`, its lines in order with each longer than 300 characters split across consecutive items, so no line of the file is longer than a reviewer's Read tool shows whole; each lone surrogate is replaced by U+FFFD. Another repository's issue holds no title or body. The run's `restricted` names the file with the roles given it. |
| `total` | integer | yes | How many issues GitHub links, those it no longer resolves for the viewer included. At least the number listed. |
| `issues` | array | yes | Each issue the file lists, in GitHub's order. |

#### Record closing issues (`record.pull_request.closing_issues`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `total` | integer | yes | The request's `total`. |
| `issues` | array | yes | The request's `issues`. |

#### Closing issue (`request.pull_request.closing_issues.issues[]`, `record.pull_request.closing_issues.issues[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `repository` | string | yes | The issue's `owner/repo`. |
| `number` | integer | yes | Its number. Positive. |
| `state` | string | yes | `OPEN` or `CLOSED`. |
| `same_repository` | boolean | yes | Whether it is in the reviewed repository; only such an issue's text is given. |
| `body_characters` | integer | yes | The full length of its body, in characters; 0 for another repository's issue. |
| `body_given` | integer | yes | How many of those characters the file holds, at most `body_characters` and 24,000. |
| `unreadable` | boolean | no | One of `true`: GitHub did not let the reviewing account read the issue, refusing a field of its node, so it is given without its title or body and `body_given` is 0. Absent for every other issue. |

#### Source snapshot (`request.source_snapshot`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `root` | string | yes | Absolute path of the snapshot folder. |
| `manifest_path` | string | yes | Absolute path of the snapshot's manifest, which lists every file it holds and its hash and, for a lazy snapshot, every other file it can hold and its blob id. |
| `source_commit` | string | yes | The commit it holds: the head commit. |

The snapshot's manifest records each path it leaves out under `excluded_paths`, with one reason: `agent-instruction`, `binary`, `configured` (a regular file the repository's `snapshot_exclude` matches, changed or not), `file-size-limit`, `name-collision` (a path a case-insensitive file system, or a Windows short name, would merge with one the snapshot keeps; the "Threat model" section says which it keeps), `unsafe-path` (a path Windows cannot hold as it is named; the "Threat model" section lists the rules), `symbolic-link`, `non-regular` (any other entry that is not a regular file or a directory, such as a hard link, FIFO, or device), or `unextractable` (a changed document whose text extraction was refused; the "Threat model" section lists the reasons). Only `binary`, `configured`, `file-size-limit`, `name-collision`, `unsafe-path`, and `unextractable` are coverage gaps, which put a changed file in `coverage.unavailable_sources`, so the author of a pull request cannot hide a change behind the maintainer's exclusion or in a file no reviewer can read: the review is `INCOMPLETE`, and its reviewers still get the change's diff. The others are deliberate, and reviewers judge those files from the diff. A changed `binary` file whose name ends, ignoring case, in a suffix of a file type the review knows it does not read is no gap: it goes in `coverage.unreviewed_files` with the suffix that matched, the longest when several do, and the report names it. The suite ships these suffixes, and a repository's `unreviewed_suffixes` adds its own: archives (`.7z`, `.bz2`, `.cab`, `.gz`, `.jar`, `.rar`, `.tar`, `.tgz`, `.xz`, `.zip`, `.zst`), installers and packages (`.apk`, `.appx`, `.deb`, `.dmg`, `.msi`, `.msix`, `.msp`, `.nupkg`, `.pkg`, `.rpm`, `.snupkg`, `.vsix`, `.whl`), images (`.bmp`, `.gif`, `.icns`, `.ico`, `.jpeg`, `.jpg`, `.png`, `.psd`, `.tif`, `.tiff`, `.webp`), fonts (`.eot`, `.otf`, `.ttf`, `.woff`, `.woff2`), compiled binaries and symbol files (`.a`, `.class`, `.dll`, `.dylib`, `.exe`, `.lib`, `.o`, `.obj`, `.pdb`, `.pyc`, `.pyd`, `.so`, `.wasm`), and media (`.aac`, `.avi`, `.flac`, `.m4a`, `.mkv`, `.mov`, `.mp3`, `.mp4`, `.ogg`, `.wav`, `.webm`). The suffix decides only for a file the snapshot found binary, so a text file is reviewed as text whatever its name. A changed file over the size limit whose name ends in one of them, and that is no Word document or PDF, has only its first 8,000 bytes read, and is `binary` when they hold a NUL byte, so an installer too large to snapshot is unreviewed rather than a gap; any other file over the limit is never read, and it, like one whose first bytes hold no NUL byte, stays a `file-size-limit` gap. A lazy snapshot lists no excluded path under `fetchable`, so `source-file` names it with its reason and writes nothing, and `source-search` leaves it out.

A Word document (`.docx`) the pull request changes is held as its extracted text instead of its bytes, on every route, and the manifest lists it under `extracted`, an object keyed by its path whose value is its format, `docx`; its `source_hashes` entry hashes the text. Each line of the text is one paragraph or table row of the document's body and starts with its place: `[P<n>]` for the body's n-th block, a paragraph or a whole table, every paragraph counted and an empty one given no line, and `[P<n> R<r>]` for row r of the table at block n. A heading starts with a `#` for each level, up to six, and one space, and any other paragraph whose text starts with `#`, alone or after backslashes, gets one more `\` in front, as Markdown escapes it, so only a heading's line starts with `#`; a list item starts with `- ` indented two spaces a level, a row's cells are joined by ` | `, and a tracked change stays in its line as `{+inserted+}` or `[-deleted-]`. Headers, footers, footnotes, and comments are not extracted. `prepare` gives the document's diff block in `diff.patch` a header line starting `extracted:` that says so, and in place of git's binary line a diff of the base and head text, matched on the text without its places, so an inserted paragraph is one added line, and shown with them, so its new side is the snapshot file line for line and a finding's line is that file's. The base is read by the blob the diff names, from the checkout's object store, or on the tarball route from GitHub at the merge base, where the blob must start with that id and hash to its own; a base that cannot be read or extracted shows the whole head as added, and `prepare` notes why. `source-file` returns a held document's text as it returns any changed file, and `source-search` never searches it, as it searches no binary blob. An unchanged document, and every other binary format, stays `binary`.

A PDF (`.pdf`) the pull request changes is held the same way, with format `pdf`, whether or not the snapshot finds it binary, and its text is read by `pdftotext` only after the shared provider/version probe accepts the current resolved executable. Without a supported, identifiable tool or on probe failure the PDF is `unextractable`, with an explicit reason, and the review is `INCOMPLETE`. Every head/base extraction repeats the probe, then runs the checked absolute path. Each line of a PDF's text is one line of text as `pdftotext` reads it with `-raw`, in the order the PDF draws its text, and starts with `[p<page> l<line>]`, the line counted among the page's lines that hold text. Both supported families, Xpdf and Poppler, accept `-raw` and read one line per line of text with it; without it, Xpdf joins a paragraph's evenly set lines into one. They can still differ where one line's pieces are drawn apart, such as a raised suffix or the words of a widely spaced title, which Poppler may put on lines of their own. Its text is held beside the document rather than at its path, because Claude Code's file reader parses any file named `.pdf` as a PDF and refuses text there: at `source-snapshot-text/<path>.txt`, which `source_hashes` lists and hashes, while `extracted` stays keyed by the document's own path and nothing is held there. No repository path may be in `source-snapshot-text`, in any case, as none may be the manifest; the snapshot fails on one, and a manifest that lists a file there no extracted PDF names fails verification. A PDF whose held path would be longer than the room the snapshot's folder leaves is `unextractable`. `source-file` returns the held text for the PDF's path, and the diff's `extracted:` line names where the text is held.

A code file kept in an agent-configuration folder (the threat model's "Agent-configuration paths" row) is held in `source-snapshot-text` too, at its path with each agent folder spelled `dot-` and the rest of its name, such as `source-snapshot-text/dot-claude/scripts/tool.py` for `.claude/scripts/tool.py`, and the manifest lists it under `held`, an object keyed by the file's own path whose value is that held path, which `source_hashes` hashes or `fetchable` lists by the file's blob id; nothing is held at its own path. Verification refuses a `held` entry whose value is not the path the rule gives its key, whose key the manifest also hashes, fetches, or excludes, or whose value it neither hashes nor fetches, or that shares its value with another, and every file in `source-snapshot-text` must be an extracted document's text or a `held` value. Two paths held at one place, or a held path that is a document's text path, keep the first git lists, and the other is a `name-collision`, on either route: a lazy snapshot claims each path it sets aside to fetch where git lists it. `prepare` gives a changed one's diff block a header line starting `held:` that names the held path, as a PDF's `extracted:` line names its text's, and the file keeps the patch fingerprint its block gave without that line. `source-file` takes either path and returns the held one, and `source-search` names a match by the held path in a whole snapshot, where the reviewer reads it, and by the file's own path in a lazy one, which `source-file` takes.

#### Request coverage (`request.coverage`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `unavailable_sources` | array | yes | Changed files the snapshot could not hold, for size, an unsafe name, a name another spelling of one it holds, the repository's `snapshot_exclude`, or binary content of no type the review knows it does not read, changed documents whose text extraction was refused, changed paths no reviewer prompt can carry safely, and changed files whose patch GitHub's files API left out when it served the diff. |
| `unreviewed_files` | object | yes | Keyed by the path of each changed binary file of a type the review does not read; each value is the suffix its name matched. Empty when there is none. |

#### Prior finding (`request.prior_findings[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `id` | string | yes | Its ledger entry's ID, `v<version>:F<nnn>`. |
| `severity` | string | yes | One of `MUST_FIX`, `SHOULD_FIX`, or `SUGGESTION`. |
| `category` | string | yes | Its category. |
| `path` | string | yes | Where it was last reported. |
| `line` | integer | yes | The line it was last reported at. |
| `title` | string | no | Its headline, when it had one. |
| `body` | string | yes | What it said. |
| `flags` | array | no | The flags in the `flag-review-finding` store that name the finding or one of its repeats, resolved or not; absent when there are none. |

#### Prior finding flag (`request.prior_findings[].flags[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `id` | string | yes | The flag's ID, such as `RF-000001`. |
| `category` | string | yes | The flag's category, a label the user chose. |
| `rationale` | string | yes | The flag's body: why the user judged the finding wrong or noisy. |

### Specialist result

The result the bundled generic reviewer and each specialist write to their role's result file, in the shape the output contract of their prompt shows. `load_role_result` in `review_specialists.py` validates it whenever `validate-result`, `check`, or `finalize` reads it, against the role's files and the added lines of its diff, the prior findings and review comments it was given, the failing check runs it was given, and the analyzers the repository has.

#### Specialist result (`specialist-result`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `model` | string | yes | The model ID the reviewer's system prompt names, or `unknown`: one trimmed line of at most 200 characters. |
| `summary` | string | yes | A short assessment. Not blank. |
| `findings` | array | yes | Its findings, each on an added line of its own files. Empty for a role that only gives dispositions. |
| `prior_dispositions` | array | yes | Exactly one for each prior finding the role was given; empty when it was given none. |
| `comment_dispositions` | array | when the role was given review comments | Exactly one for each. |
| `ci_dispositions` | array | when the role was given failing check runs | Exactly one for each failing run its CI results list: a role that reviews files is given every one, and a role that only gives dispositions none. Empty or absent when it was given none. |

#### Specialist CI disposition (`specialist-result.ci_dispositions[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `check_id` | string | yes | The failing run's ID, as in `K1`. Each once. |
| `disposition` | string | yes | One of `reported` or `unrelated`. |
| `finding` | integer | when `disposition` is `reported` | The 0-based index of the finding in this result that reports the failure. Absent when unrelated. |
| `rationale` | string | when `disposition` is `unrelated` | Why the failure does not come from the role's files. Not blank. Absent when reported. |

#### Specialist finding (`specialist-result.findings[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `path` | string | yes | One of the role's files, as its `diff --git` header names it. |
| `line` | integer | yes | A number shown on an added line of that file in the role's diff. |
| `severity` | string | yes | One of `MUST_FIX`, `SHOULD_FIX`, `SUGGESTION`, `MUST FIX`, or `SHOULD FIX`; the last two are read as the first two. |
| `title` | string | yes | A headline: one trimmed line of at most 120 characters. |
| `category` | string | when the specialists manifest declares `finding_categories` | One of those categories, matched ignoring case. Without them, the role's own category is recorded in its place, though a `category` given anyway must still be a string. |
| `body` | string | yes | The problem. Not blank. |
| `analyzer` | object | no | How a diagnostic analyzer could catch it instead. |
| `repeats` | integer or string | no | The finding it repeats: the 0-based index of another finding in this result, or the ID of a prior finding this result judges `still_present` or `partially_addressed`. At least as severe, and not itself a repeat. A link to a finding of another category is dropped. |

### Review record

A review version's JSON record, the archive's source of truth, validated by `validate_record` in `review_records.py` whenever it is written or read.

#### Record (`record`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `schema_version` | integer | yes | One of `1`, `2`, or `3`. A review writes `3`; a `1` record, written before unreviewed files were recorded, is still read, and has no `review.coverage.unreviewed_files`; a `2` record, written before flags could set a finding aside, is still read, and has no `review.flagged` and no `APPROVED_WITH_FLAGGED` verdict. A release that writes `2` refuses a `3` record, so once a review is archived as `3`, an earlier release of these skills cannot read that pull request's records. |
| `repository` | string | yes | The `owner/repo` identity. |
| `pull_request` | object | yes | The pull request reviewed. |
| `review` | object | yes | This review version. |
| `findings` | array | yes | This review's findings. |
| `prior_dispositions` | array | yes | One per prior finding the review was given; empty for an initial review. |
| `ledger` | array | when a finding has `repeats` | Every problem raised on the pull request since its latest initial review, one entry each, ordered by version and finding ID. Absent from records written before ledgers, which read as having no history. |
| `github_comments` | array | with `comment_dispositions` | The open review comments the reviewers were given, at least one. |
| `comment_dispositions` | array | with `github_comments` | Exactly one per comment. |
| `ci_dispositions` | array | no | Each reviewer's account of each failing check run `pull_request.ci` lists, which needs it. Absent when no reviewer was given a failing run. The report shows them under **CI Failures**. |
| `artifacts` | object or null | no | Hashes that tie the record to its Markdown report, added when the pair is written, so every archived record has them. Null reads as absent. |

#### Record pull request (`record.pull_request`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `number` | integer | yes | Its number. Positive. |
| `url` | string | yes | Its web address. |
| `title` | string | yes | Its title. |
| `base_ref` | string | yes | The branch it merges into. |
| `base_sha` | string | yes | The base commit. |
| `head_sha` | string | yes | The head commit reviewed. |
| `head_ref` | string | no | Its head branch; absent from older records. |
| `body_characters` | integer | with `body_given` | The full length of its description, in characters; absent from records written before reviewers were given it. |
| `body_given` | integer | with `body_characters` | How many of those characters reviewers were given, at most `body_characters`. |
| `closing_issues` | object | no | The issues the pull request closes and how much of each a specialist was given; absent when no specialist was given them. The report shows it as a **Closing issues** row. |
| `ci` | object | no | The head's check runs as the reviewers were given them, without the run's file; absent when they were given none, as an entrypoint reviewer is, and from older records. The report shows it as a **CI** row. |

#### Review (`record.review`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `version` | integer | yes | This version, counting from 1 per pull request. A version is never overwritten. |
| `mode` | string | yes | One of `initial` or `re-review`. |
| `reviewed_at` | string | yes | When it was recorded, as an ISO 8601 time. |
| `summary` | string | yes | The reviewer's summary. |
| `verdict` | string | yes | One of `APPROVED`, `APPROVED_WITH_FLAGGED`, `CHANGES_REQUESTED`, or `INCOMPLETE`. `INCOMPLETE` needs `coverage.unavailable_sources`, and `APPROVED_WITH_FLAGGED` needs `flagged`. |
| `counts` | object | yes | Keyed by severity: `MUST_FIX`, `SHOULD_FIX`, and `SUGGESTION`, each the number of this review's findings of that severity. |
| `adapter` | object | yes | The reviewer that produced it. |
| `coverage` | object | no | Changed files no reviewer saw in full. Present only when one of its lists or objects is not empty. |
| `reviewers` | array | no | The reviewers that ran, at least one; absent from older records. |
| `patches` | object | no | Keyed by changed file path; each value is that file's [patch fingerprint](#patch-fingerprint-recordreviewpatchespath), so the next re-review can tell which files changed since. Not empty; absent from older records. |
| `scope` | object | no | A re-review's scope. Only a re-review has one; absent from older records. |
| `dispatch` | string | no | One of `subagents`, `copilot-host`, or `inline`. How the reviewers were worked: as subagents (or by a Claude Code Workflow), by the bounded Copilot CLI host, or inline by the orchestrating session. Absent from older records. |
| `snapshot` | object | no | The [source snapshot](#source-snapshot-measured-recordreviewsnapshot) the reviewers read: where it came from, how large it was, and how long `prepare` took around it. Absent from older records. |
| `flagged` | object | no | The open ledger entries the verdict set aside, keyed by ledger ID, such as `v1:F001`, each an array of the IDs of the flags that set it aside, such as `RF-000001`, distinct and in order. A flag sets an entry aside when it names the finding that opened the entry or one of its repeats, its `review_sha256` is the hash of the archived record of the review it names, and its category is `false-positive` or `incorrect-claim`, exactly. Each key names an open entry of this record's `ledger`, so a record without one has none. Not empty; absent when the verdict set nothing aside, and never in a record whose `schema_version` is below `3`. |

#### Review coverage (`record.review.coverage`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `unavailable_sources` | array | yes | Distinct changed files whose source the snapshot could not provide, so reviewers saw only their diff, and changed paths no reviewer prompt can carry safely, which no reviewer was given. One makes the verdict `INCOMPLETE` unless findings request changes. |
| `uncovered_files` | array | no | Distinct changed files no specialist covers and no specialist that shares its files reviews, left unreviewed because the manifest sets `uncovered` to `ignore`. A deliberate opt-out that does not change the verdict. |
| `unreviewed_files` | object | no | Keyed by the path of each changed binary file of a type the review does not read, as the [request's](#request-coverage-requestcoverage) lists it; each value is the lowercase suffix its name ends in that matched. Never one of `unavailable_sources`, and does not change the verdict. Only in a `schema_version` `2` record. |

#### Reviewer that ran (`record.review.reviewers[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `id` | string | yes | The specialist or reviewer, unique in the list. |
| `category` | string | yes | Its category. |
| `files` | integer | yes | How many changed files it covered. Not negative, as for each count here. |
| `findings` | integer | yes | How many findings it raised. |
| `retries` | integer | yes | How many times it was rerun. |
| `dispositions_only` | boolean | yes | Whether it only gave dispositions: the role reviews nothing new, because none of its files changed or every specialist matching them is closed (or, for the generic reviewer, the manifest sets `uncovered` to `ignore`). |
| `model` | string | no | The model it reported running on: one trimmed line of at most 200 characters. Absent for a repository entrypoint reviewer and from older records. |
| `effort` | string | no | The reasoning effort the run started it at, one of `low`, `medium`, `high`, `xhigh`, or `max`: its specialist's `effort`, else the configuration's `reviewer_effort`, raised by its `size_effort` for a large change. The report shows it beside the model. Absent where it started at the session's or its agent's own effort: an inline reviewer, a reviewer no effort names, a runtime whose reviewers take none, and older records. |
| `summary` | string | no | Its own summary, which the report shows under its bold `id`. Present on each specialist of a review that ran more than one; absent for a single reviewer, whose summary is the review's, and from older records. Not blank. |
| `seconds` | integer | no | Whole seconds from handing it the role to its accepted result, reruns included, and 0 for a result dated less than a second before it was handed out; absent when not timed or when the result is dated a second or more before. |
| `files_read` | integer or null | with `bytes_read` | How many distinct files of the source snapshot, not counting its manifest, it opened, with Read or a Grep of one file, or fetched or found with `source-file`, as the reviewer guard logged them, reruns included. Null when no guard counted its reads (an inline, Copilot CLI host, Codex, or general-purpose fallback reviewer), which means unknown, not zero. Absent from older records. |
| `bytes_read` | integer or null | with `files_read` | Those files' total size in bytes, each counted whole whatever part of it was read; null together with `files_read`. |
| `searches` | integer or null | no | How many times it searched the source snapshot, apart from the files it read: a Grep of a folder or a Glob whose path is the snapshot, a folder in it, or the run folder holding it, or a `source-search`, as the reviewer guard logged them, reruns included. Only with `files_read`; null when `files_read` is, and when the run counted reads before it counted searches, which means unknown, not zero. Absent from older records. |

#### Source snapshot measured (`record.review.snapshot`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `source` | string | yes | One of `checkout`, `checkout-lazy`, or `tarball`. Where the snapshot came from: the configured checkout's git objects (a fixture canary's throwaway repository counts as a checkout), written whole, or `checkout-lazy`, its changed files and analyzer settings written and every other file fetched when a reviewer asked for it; or GitHub's tarball. |
| `files` | integer | yes | How many files it held when `prepare` wrote it, its own manifest left out. Not negative, as for each count here. |
| `bytes` | integer | yes | Their total size in bytes. |
| `diff` | object | no | Where the [diff came from](#diff-source-recordreviewsnapshotdiff) when GitHub's diff endpoint refused it over one of its limits. Absent when the endpoint served it, and from older records. |
| `excluded` | object | no | Keyed by exclusion reason, a lowercase name of at most 40 letters and hyphens, as the snapshot's manifest records it under `excluded_paths`. Each value is the positive number of the head's paths left out for that reason, every path the head holds counted on every route. An empty object when nothing was left out. Absent from older records. |
| `seconds` | object | yes | How long each [phase](#snapshot-phase-seconds-recordreviewsnapshotseconds) of `prepare` took. |

#### Diff source (`record.review.snapshot.diff`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `source` | string | yes | One of `checkout` or `files-api`. Where `prepare` read the diff: git's diff in the configured checkout, from the merge base GitHub names to the head, or GitHub's files API, its patches joined into git's form. |
| `limit` | string | yes | The limit GitHub's diff endpoint named, as a count and what it counts, as in `300 files`. |

#### Snapshot phase seconds (`record.review.snapshot.seconds`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `fetch` | number | yes | Fetching the head: checking the checkout's remote and fetching the pull request's head when the commit is not local, or downloading GitHub's tarball and checking it against the commit's tree. Seconds to a tenth, not negative, as for each value here. |
| `materialize` | number | yes | Writing the snapshot and hashing each file, from the checkout's objects or the tarball. |
| `prompts` | number | yes | Writing the request and every role's prompt and work files. |

#### Patch fingerprint (`record.review.patches.<path>`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `sha256` | string | yes | SHA-256 of the file's added and removed lines and header lines, never hunk positions or context. For a file GitHub's files API gives no patch for, a binary or a diff too large to show, its header lines and `omitted blob <head blob> changes <n> additions <n\|none>`, with forty zeros for a removed file's head blob and a random value for a head blob GitHub does not name, so that file never matches (see "Re-review scope" in [code-review operations](code-review-operations.md)). |
| `lines` | integer | yes | How many changed lines the file has, GitHub's `changes` count for a file whose patch it leaves out. Not negative. |

#### Re-review scope (`record.review.scope`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `requested` | string | yes | One of `auto`, `full`, or `incremental`. |
| `used` | string | yes | One of `full` or `incremental`. `incremental` needs the changed counts. |
| `reason` | string | yes | Why that scope ran. |
| `since_version` | integer | yes | The earlier version it compared with. |
| `files_changed` | integer or null | yes | Files changed since that version, at most `files_total`; null, with `lines_changed`, when it could not compare. |
| `files_total` | integer | yes | The pull request's changed files. |
| `lines_changed` | integer or null | yes | Changed lines changed since that version, at most `lines_total`; null with `files_changed`. |
| `lines_total` | integer | yes | The pull request's changed lines. |

#### Record adapter (`record.review.adapter`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `name` | string | yes | The ID of the reviewer that ran: `generic` for the suite's generic reviewer, whether the repository is configured with it or it ran in place of a repository reviewer (`source` `generic-fallback`), and the manifest's `id` for a repository reviewer, which for a configured review `skill` is the configured reviewer's ID. |
| `protocol_version` | integer | yes | One of `1`. |
| `scope` | string | yes | One of `generic` or `repository`. |
| `source` | string | no | One of `generic`, `trusted-ref`, `reviewer-root`, `base`, `default-branch`, or `generic-fallback`. `reviewer-root` is a repository reviewer read from another checkout, its configured `reviewer_root`, at its trusted ref. Where the reviewer came from: with scope `generic`, the suite's generic reviewer the repository is configured with (`generic`) or one that ran in place of a configured review skill the base predates and the default branch's tip could not supply (`generic-fallback`); with scope `repository`, the commit `source_commit` names, which is the configured trusted ref, the pull request's base, or the default branch's tip when the base predates the review skill. Absent from older records. |
| `source_root` | string | when `source` is `reviewer-root` | The `reviewer_root` checkout the reviewer's files were read from, as configured: a trimmed single line. Present with that source alone. |
| `source_commit` | string or null | yes | The commit a repository reviewer's files were read at, in `source_root` when the record names one; null for the generic reviewer. |
| `source_hashes` | object | yes | Keyed by path of each loaded reviewer file; each value is the SHA-256 of its exact committed bytes. A suite profile a specialist names is keyed by its `suite:<name>` reference, with the SHA-256 of the suite's deployed file. Whenever the generic reviewer has a role, alone or beside specialists, its deployed instructions, `references/generic-reviewer.md`, are keyed `suite:generic-review` the same way. Each language guidance file a prompt embeds is keyed by its reference, `suite:language/<name>` for the suite's and `private:language/<name>` for a configured folder's, with the SHA-256 of the bytes `prepare` read, whose text, a leading byte-order mark and the blank lines around it left out, the prompt embeds. A generic reviewer's record otherwise holds no key, and one written before the instructions were hashed is empty. |
| `reviewer` | string | yes | The reviewer the result named. |
| `status` | string | yes | One of `complete`, `partial`, or `failed`. Only a complete result is archived. |
| `usage` | object or null | yes | The usage object the reviewer returned, or null. Never estimated or priced. |

#### Finding (`record.findings[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `id` | string | yes | `F001`, `F002`, and so on, in order of path, line, and candidate key. IDs restart in every review. |
| `candidate_key` | string | yes | The reviewer's own key for it. |
| `severity` | string | yes | One of `MUST_FIX`, `SHOULD_FIX`, or `SUGGESTION`. |
| `category` | string | yes | Its category. |
| `path` | string | yes | The changed file. |
| `line` | integer | yes | A positive line number in the changed file. |
| `title` | string | no | A headline: one trimmed line of at most 120 characters. Absent from older records. |
| `body` | string | yes | The problem. |
| `evidence` | string | yes | What shows it. |
| `source` | string | yes | The reviewer that raised it. |
| `analyzer` | object | no | How a diagnostic analyzer could catch it instead. |
| `repeats` | object | no | The finding it repeats, which it is counted with: one in this review, or the first finding of an earlier ledger entry. At least as severe, and not itself a repeat. A record the core builds holds no link to a finding of another category, letter case aside, since it drops one; a record written before then may, and validation does not refuse it. |
| `location` | string | no | Where in a changed document the finding's line is, as `finalize` reads it from the place that line of the document's extracted text starts with: `paragraph <n>`, then `, table row <r>` and `, under the heading "<heading>"` when they apply, the heading cut to 80 characters, or, for a PDF, `page <p>, line <l>`. One trimmed line of at most 200 characters, which the suite adds and a reviewer's result may not carry. Absent from a finding on any other file, and from older records. |

#### Analyzer coverage (`record.findings[].analyzer`, `specialist-result.findings[].analyzer`, `synthesis-result.recommendations[].target.analyzer`, `insights.recommendations[].target.analyzer`, `insights.synthesis.superseded[].recommendations[].target.analyzer`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `coverage` | string | yes | One of `available`, `known`, or `custom-candidate`: a rule in an analyzer the repository already has but does not enforce, a rule in an established analyzer it does not use, or a pattern no rule covers. |
| `tool` | string | yes | The analyzer: at most 100 characters, with no whitespace, backticks, pipes, or angle brackets. In a specialist result, an `available` tool is one the repository's analyzer inventory lists, matched ignoring case, and a `known` one is not. |
| `rule` | string | yes | The rule, written like `tool`. For `custom-candidate`, a lowercase kebab-case pattern name of at most 60 characters. |

#### Finding reference (`record.findings[].repeats`, `record.ledger[].repeats[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `version` | integer | yes | The review version of the finding. |
| `id` | string | yes | Its finding ID in that version. |

#### Prior disposition (`record.prior_dispositions[]`, `specialist-result.prior_dispositions[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `finding_id` | string | yes | The prior finding: its ledger entry's `v<version>:F<nnn>` in a record with a ledger or a specialist result, or a bare finding ID of the version it compared with in an older record. Unique. |
| `disposition` | string | yes | One of `addressed`, `partially_addressed`, `still_present`, `superseded`, or `unable_to_verify`. |
| `rationale` | string | yes | Why. Not blank. |

#### Ledger entry (`record.ledger[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `version` | integer | yes | The review version where the problem first appeared. |
| `id` | string | yes | Its finding ID in that version. |
| `severity` | string | yes | One of `MUST_FIX`, `SHOULD_FIX`, or `SUGGESTION`. |
| `category` | string | yes | Its category. |
| `state` | string | yes | One of `open`, `closed`, or `unverified`. `open` when its latest judgment raised or repeated it or found it `still_present` or `partially_addressed`; `closed` when `addressed` or `superseded`; `unverified` when `unable_to_verify`. Open entries count toward the verdict, except those `review.flagged` names. |
| `judged_in` | integer | yes | The version that last raised, repeated, or disposed of it. |
| `dispositions` | array | yes | Each later review's disposition of it, oldest first. |
| `repeats` | array | yes | The findings linked to it as repeats, oldest first. |

#### Ledger disposition (`record.ledger[].dispositions[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `version` | integer | yes | The later review that judged it. |
| `disposition` | string | yes | One of `addressed`, `partially_addressed`, `still_present`, `superseded`, or `unable_to_verify`. |

#### Review comment (`record.github_comments[]`, `request.github_comments[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `id` | string | yes | `C1`, `C2`, and so on, unique. |
| `author` | string | yes | The person who started the thread. |
| `path` | string | yes | The file it is on. |
| `line` | integer or null | yes | Its line, or null when it has none. |
| `outdated` | boolean | yes | Whether the code it was on has changed since. |
| `body` | string | yes | The thread's first comment, which may be empty. |
| `url` | string | yes | Its web address. |

#### Comment disposition (`record.comment_dispositions[]`, `specialist-result.comment_dispositions[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `comment_id` | string | yes | The comment's ID. Unique. |
| `disposition` | string | yes | One of `addressed`, `partially_addressed`, `still_present`, `superseded`, or `unable_to_verify`. |
| `rationale` | string | yes | Why. Not blank. |

#### CI disposition (`record.ci_dispositions[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `check` | string | yes | The failing run's ID in `pull_request.ci.failing`, as in `K1`. |
| `reviewer` | string | yes | The reviewer that accounted for it. Once per reviewer and run. |
| `disposition` | string | yes | One of `reported` or `unrelated`. |
| `finding` | string | when `disposition` is `reported` | The ID of the record's finding that reports it. Absent when unrelated. |
| `rationale` | string | when `disposition` is `unrelated` | Why the reviewer judged it unrelated to its files. Absent when reported. |

#### Artifacts (`record.artifacts`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `payload_sha256` | string | yes | SHA-256 of the record without its artifacts. |
| `markdown_sha256` | string | yes | SHA-256 of the Markdown report, which names the payload hash. |

### Flag store

The flag store shared by `flag-review-finding` and `review-insights`, validated by `validate_store` in `review_flags.py` whenever it is read or written. A version 1 store is read as version 3 with no review versions or review hashes, and a version 2 store as version 3 with no review hashes, so their flags set no finding aside until they are added again. A store is read only up to 4194304 bytes (4 MiB), so a change that would write a larger one is refused and leaves the store as it was. `add`, `edit`, and `resolve` refuse a store, named by `--store` or `CODE_REVIEW_FLAGS`, inside a skills directory (this suite's own, `~/.claude/skills`, or `~/.agents/skills`) before anything is written, the lock's folder beside it included, as does a `review-insights` decision that would resolve flags in it.

#### Flag store (`flag-store`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `schema_version` | integer | yes | One of `3`. |
| `next_id` | integer | yes | The number the next flag gets. Greater than every allocated one. |
| `flags` | array | yes | The flags, oldest first. |

#### Flag (`flag-store.flags[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `id` | string | yes | `RF-` and six digits, unique. |
| `status` | string | yes | One of `open` or `resolved`. |
| `created_at` | string | yes | When it was added, as an ISO 8601 time. |
| `resolved_at` | string or null | yes | When it was resolved, as an ISO 8601 time; null while open. |
| `repository` | string or null | yes | The `owner/repo` it is about, or null. |
| `pull_number` | integer or null | yes | The pull request it is about, or null. `flag-review-finding add` writes one only with its `repository`; an older flag's pull request without one loads and links to nothing. |
| `review_version` | integer or null | yes | The review version its finding is in, which needs `pull_number`; or null. `flag-review-finding add` writes one only with its `finding_id`; an older flag's review version without one loads and links to nothing. |
| `review_sha256` | string or null | yes | The lowercase hexadecimal SHA-256 of the record of the review its finding is in, as `payload_hash` in `review_records.py` computes it, which needs `review_version` and `finding_id`; or null. `flag-review-finding add` writes it with every finding it names. A review sets the flag's finding aside only while the archived record of that version has this hash, so a flag left from an archive that started again, whose version holds another review, and one with none, sets nothing aside. |
| `finding_id` | string or null | yes | The finding it names in that review version, or null. `flag-review-finding add` writes only a finding ID that review has; its form is not checked when read, so an older flag's ID loads and links to nothing. |
| `category` | string | yes | Its category. Not blank. Only `false-positive` and `incorrect-claim`, exactly, set the finding it names aside in a later review's verdict; any other category records an observation and leaves the finding counting. `flag-review-finding` writes at most 120 characters; an older, longer one loads. |
| `body` | string | yes | The observation. Not blank. `flag-review-finding` writes at most 4000 characters; an older, longer one loads. |
| `resolution` | string or null | yes | How it was resolved; null while open. |

### Review state

The mutable state `review-prs` keeps per repository, at `~/.coding-agent-skills/code-review/state.json` unless the `CODE_REVIEW_STATE` environment variable names another file, validated by `validate_state` in `review_state.py` whenever it is read or written. A missing file is an empty state. `advance` changes it under the state lock and only ever moves a watermark forward, and refuses a state file inside a skills directory (this suite's own, `~/.claude/skills`, or `~/.agents/skills`) before it takes the lock.

#### Review state (`state`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `schema_version` | integer | yes | One of `1`. |
| `repositories` | object | yes | Keyed by `owner/repo` identity; each value is a [repository's state](#repository-state-staterepositoriesrepository). |

#### Repository state (`state.repositories.<repository>`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `merged_since` | string | no | The merged-pull watermark: pull requests merged on or after this UTC date are eligible. Its first ten characters are a `YYYY-MM-DD` calendar date, and only they are read; `validate_state` refuses any other value, so a state that holds one fails every operation that reads it. Absent until a batch run first advances it. |
| `updated_at` | string | no | The UTC date of the batch run whose `advance` last moved the watermark. |

### Tracker record

The pull requests `update-pr-dashboard` holds, the AI review of each row it showed with the review version that identifies it, and the base each of the user's own reviews is compared from with GitHub's ID for that review, beside the file the code-review configuration path leads to, through any symbolic link, and named after that file as its folder opens it: `tracker.json` for the file `config.json` opens, `<name>.tracker.json` for the file `<name>.json` opens, and `<file name>-tracker.json` for any other, such as `work.cfg-tracker.json` for `work.cfg` and `work-tracker.json` for `work`, so no two configurations in one folder share a record, whatever their suffixes, and a name given in another case than the folder stores, such as `config.JSON` where the folder folds case, has the record of the file it opens, unless that file has a second hard link, when it has the `<file name>-tracker.json` record of the name given. A code-review configuration found where the record goes is refused, naming that cause, and is never read or replaced as a record. `validate_tracker_record` in `update_pr_dashboard.py` validates it whenever it is read or written. Each `update` that writes the dashboard reads it, to name each review that went stale since and to compare each of the user's own reviews from the base it recorded for it, then replaces it. `override` reads it: a `--set` must name a pull request it lists, and the listing marks each override it does not. `review-arguments` reads it: a confirmed pull request must be a row it holds as `missing` or `stale`. A missing file holds no pull request. `update` refuses a configuration inside a skills directory (this suite's own, `~/.claude/skills`, or `~/.agents/skills`) before reading or locking anything, so no record is written there.

#### Tracker record (`tracker`)

A review of the user's, here and in the [user review](#tracker-user-review-trackeruser_reviewspull), is one with a decision, a body, or a comment that starts a thread; the review GitHub records for replies to review threads alone is not one, so among the pull requests `collect` reads from the tracked repositories a reply neither makes a pull request one the user has reviewed nor replaces their latest review, and a repository is not named on an `UNTRACKED_REPOSITORY` line because the user only replied there.

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `schema_version` | integer | yes | One of `1`, `2`, `3`, or `4`. An update writes `4`; a `1` record, written before records held reviews, is still read, as holding no reviews, a `2` record, written before records held the user's own reviews, as holding none of those, and a `2` or `3` record, written before records identified a review beside its commit, as naming no review version and no user review ID, so each of its reviews is told apart by its commit alone. |
| `pulls` | array | yes | Every pull request the last update collected that the configured user authored, is asked to review, or has reviewed, whether or not its row was shown, as `owner/repo#number` keys matched ignoring case, each once. |
| `reviews` | object | when `schema_version` is `2`, `3`, or `4` | Keyed by the `owner/repo#number` key of each row the last update showed, a pull request `pulls` lists; each value is that row's [AI review](#tracker-review-trackerreviewspull). |
| `user_reviews` | object | when `schema_version` is `3` or `4` | Keyed by the `owner/repo#number` key of each pull request `pulls` lists that the configured user did not author and whose latest review by them is `APPROVED`, `CHANGES_REQUESTED`, or `COMMENTED`, shown or not, when a base is known for it; each value is that review's [base](#tracker-user-review-trackeruser_reviewspull). |

#### Tracker review (`tracker.reviews.<pull>`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `state` | string | yes | One of `missing`, `current`, `stale`, or `incomplete`: the row's AI review state. |
| `reviewed_head_sha` | string or null | yes | The head its latest AI review covered; null exactly when `state` is `missing`. |
| `reviewed_version` | integer or null | when `schema_version` is `4` | That review's version, at least `1`, which tells a review written again at the same head, as `review-prs --re-review` writes one on a new base, from the one before it; null when `state` is `missing`, for a migrated legacy review, which has no version, and when the update's input named none. The next update names a review that went stale since as written since when its head differs or, both versions being known, its version differs; a null on either side is compared by the head alone. |

#### Tracker user review (`tracker.user_reviews.<pull>`)

GitHub keeps no base commit for a user's review, so the update records one: the tip of the pull request's base branch it collected the first time it saw the review, kept by each later update that collects the pull request while that review stays the user's latest. A review is the same while its commit is the same and, when both the record and the collection name one, its GitHub ID is too, so a review the user makes again at the same commit, such as after a retarget made the pull request read changed, takes the tip collected with it. A record that names no ID, one written before version 4 or from an input that collected none, cannot tell such a review from the one it holds: a review made again at the same commit before the first update that records its ID keeps the earlier base, and that update records the ID, so later reviews are told apart. An update that does not collect the pull request, one scoped to other repositories or run while it is closed, forgets its base, as it forgets the record's other entries for it, and the next update that collects it records the tip then. The update compares the review's commit with that base, rather than with the base branch as it is now, to decide whether the pull request changed since the review, and with the base branch as it is now when GitHub can no longer compare the recorded base.

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `user_review_sha` | string | yes | The commit the user's latest review was made on. |
| `base_sha` | string | yes | The tip of the base branch the update collected when it first saw that review as the user's latest. |
| `user_review_id` | string or null | when `schema_version` is `4` | GitHub's ID for that review (`PullRequestReview.id`); null when the update's input named none. A record that names none for a review the collection still finds at the same commit takes the ID collected then. |

### Legacy review index

A pull request migrated from the legacy review skills keeps a `legacy-review.json` index beside the copied `legacy-review.md`. It remains readable as a reviewed head; its findings were never converted. `legacy_index` in `review_operation.py` reads it, and treats an index that fails these rules as absent, so the pull request is offered for review again. See "Legacy reviews" in [Code-review operations](code-review-operations.md#legacy-reviews).

#### Legacy review index (`legacy-index`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `schema_version` | integer | yes | One of `1`. |
| `kind` | string | yes | One of `legacy-review-index`. |
| `repository` | string | yes | The `owner/repo` of the archive folder it is in, in any case. |
| `pull_number` | integer | yes | The pull request of the archive folder it is in. |
| `reviewed_at` | any | yes | When the legacy review was written, as an ISO 8601 time. Not checked when read. |
| `reviewed_head_sha` | string | yes | The head commit the legacy review covered. |
| `verdict` | string | yes | The legacy verdict, normally `APPROVED` or `CHANGES REQUESTED`. Its type is checked when read, but its string value is not; dashboards replace spaces with underscores. A non-string or missing verdict makes the index absent. |
| `source_sha256` | any | yes | A hash of the legacy review's content. Not checked when read. |
| `source_path` | any | yes | Where the legacy review was copied from. Not checked when read. |
| `source_file_sha256` | any | yes | SHA-256 of the legacy review file. Not checked when read. |

### Fixture pull request

A fixture canary, `prepare --canary --fixture <directory>`, reviews a fixture directory in place of a pull request: `base/` and `head/` hold the change as two trees, and `pull.json` the pull request around it, validated by `validate_fixture_pull` in `review_canary.py`. `prepare` commits each tree's files, byte for byte, to a throwaway repository, and takes the base and head commits and the diff from it. It leaves out each AppleDouble sidecar, the `._<name>` file macOS writes beside `<name>` on a FAT, exFAT, or SMB volume, which ejryan89-skill-core's `apple_double.is_sidecar` takes for one only when `<name>` is beside it and the file opens with the AppleDouble header, since `._<name>` is a legal name everywhere and macOS writes these itself, so refusing them would rule such volumes out; any other `._` file, one it cannot read included, stays. A fixture tree holds only regular files and folders, at paths git accepts in an index (none inside `.git`, for one). A re-review canary's prior record is a `record`, the pull request's first review. With `manifest_path`, the fixture's reviewer is that manifest, read from the base commit; without it, the suite's generic reviewer. See "Fixture canaries" in [Code-review operations](code-review-operations.md#fixture-canaries).

#### Fixture pull request (`fixture-pull`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `schema_version` | integer | yes | One of `1`. |
| `repository` | string | yes | The `owner/repo` the fixture stands for, in any case; the record names it, and no configuration needs to. |
| `number` | integer | yes | The pull request's number, from 1. |
| `title` | string | yes | Its title. Not blank. |
| `base_ref` | string | yes | Its base branch. Not blank. |
| `head_ref` | string | yes | Its head branch. Not blank. |
| `threads` | array | yes | The unresolved review threads a person started, in order, which `prepare` numbers `C1`, `C2`, and so on. May be empty. |
| `manifest_path` | string | no | A reviewer manifest in the `base/` tree, as a repository-relative path, read from the base commit as a configured repository's `manifest_path` is. Without it, the suite's generic reviewer reviews the fixture. |
| `body` | string | no | Its description, which reviewers are given as they are a pull request's. May be empty; without it, the description is empty. |
| `document_stage` | string | no | The stage of the design document the fixture holds: `draft`, `review`, or `final`. `prepare` gives each role of the suite's design-review profile the stage's one fixed sentence, which sets the bar its instructions' "Document stage" section gives; without it, no stage is named, and the profile holds the document to `review`. `review-document` writes it. |
| `closing_issues` | array | no | The issues the pull request closes, in order, which a specialist whose `inputs` name `closing-issues` is given as GitHub's would be. Without it, the pull request closes none. |
| `check_runs` | object | no | The head's check runs, keyed by the fields GitHub's checks API gives them: `total_count` and `check_runs`, one page of a commit's runs read as `prepare` reads GitHub's, and an optional `annotations`, each run's annotations keyed by its ID. Every reviewer of specialists is given them as a review of GitHub's pull request is. Without it, no reviewer is given CI results, as `review-document`'s fixtures are not. |

#### Fixture closing issue (`fixture-pull.closing_issues[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `number` | integer | yes | Its number, from 1. |
| `state` | string | yes | `OPEN` or `CLOSED`. |
| `title` | string | yes | Its title. May be empty. |
| `body` | string | yes | Its body. May be empty. |
| `repository` | string | no | Its `owner/repo`, in any case. Without it, the fixture's own. |
| `unreadable` | boolean | no | One of `true`: the issue stands for one GitHub did not let the reviewing account read, which is given without its title or body. |

#### Fixture thread (`fixture-pull.threads[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `author` | string | yes | The person who started the thread. Not blank. |
| `path` | string | yes | The file it is on. Not empty; a blank one is a path. |
| `line` | integer or null | yes | Its line, from 1, or null when it has none. |
| `outdated` | boolean | yes | Whether the code it was on has changed since. |
| `body` | string | yes | The thread's first comment. Not blank. |
| `url` | string | yes | Its web address. Not blank. |

### Insights report

The report `review-insights report` writes to `<summary_root>/<set>/<start>--<end>/insights.json`, with a Markdown projection beside it, and that `synthesize`, `decide`, and `decide-custom` record into. `load_report` in `review_insights.py` reads it back. It upgrades a report of any earlier version, 1 to 9, to the current one, 10, and refuses any other version, but outside `signals` it checks only the fields it uses and rejects no unlisted field. The `signals` subtree is validated against its tables by `review_signals.read`, which refuses a missing field, a field of the wrong type, and a field its table does not list, so a report whose signals carry an unlisted field is refused on load as `<path> has invalid signals: <reason>`. So the other tables are checked against the reports `create_report`, `synthesize`, `decide`, and `decide-custom` write, as the adapter request's are against what its writer writes, and not against a validator. A change to the report's shape raises `SCHEMA_VERSION`, adds the step that upgrades the version before it, and records the new shape in `tests/code-review/test_format_contract.py`, which fails while the report's tables differ from the shape recorded for the current version. "Review insights" and "Synthesis" in [Code-review operations](code-review-operations.md#review-insights) describe how the report is built.

#### Report (`insights`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `schema_version` | integer | yes | One of `10`. |
| `repository_set` | string | yes | The set the report summarizes, or `repositories-<digest>` for an explicit repository list. |
| `repositories` | array | yes | The `owner/repo` identities analyzed, sorted. |
| `start_date` | string | yes | The first day of the range, as `YYYY-MM-DD`. |
| `end_date` | string | yes | The last day of the range, as `YYYY-MM-DD`. |
| `record_count` | integer | yes | The review records reviewed in the range. |
| `finding_count` | integer | yes | The findings analyzed, each counted once across the reviews that carry it. |
| `severity_counts` | object | yes | The analyzed findings keyed by severity, each a count. |
| `category_counts` | object | yes | The analyzed findings keyed by category, each a count. |
| `recommendations` | array | yes | The category recommendations, then the analyzer recommendations, then the synthesized ones. |
| `next_recommendation_number` | integer | yes | The first `REC-` number the report has never given, so a subject a regeneration drops never has its ID given again. |
| `records` | array | yes | Every review record the report analyzed. |
| `synthesis` | object or null | yes | The synthesis of this range; null in a report upgraded from before version 7 until it is regenerated. |
| `signals` | object | yes | The consistency signals of this range and the candidates found in its guidance, computed before the synthesis and never decided; empty in a report upgraded from before version 9 until it is regenerated. |

#### Analyzed record (`insights.records[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `path` | string | yes | The record's JSON file. |
| `repository` | string | yes | Its repository. |
| `pull_number` | integer | yes | Its pull request. |
| `review_version` | integer | yes | Its review version. |
| `payload_sha256` | string | yes | The record's payload hash, from its `artifacts`. |

#### Recommendation (`insights.recommendations[]`, `insights.synthesis.superseded[].recommendations[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `id` | string | yes | `REC-` and at least three digits; a subject keeps its ID when the report is regenerated. |
| `kind` | string | yes | One of `category`, `analyzer`, or `synthesized`. |
| `finding_count` | integer | yes | The findings it covers, or for a synthesized one, its evidence references. |
| `decision` | string | yes | One of `accepted`, `rejected`, or `deferred`: the latest decision, `deferred` until one is recorded. |
| `decision_history` | array | yes | Every decision recorded, oldest first. |
| `linked_flags` | array | yes | The open flag IDs linked when the report was written: for a category or analyzer recommendation, the flags naming one of its findings; for a synthesized one, the flags its synthesis named. |
| `reviewers` | array | yes | Its findings counted by the reviewer and model that raised them; empty for a synthesized one. |
| `category` | string | no | A category recommendation's finding category. |
| `recommendation` | string | no | A category or analyzer recommendation's suggested action. |
| `coverage` | string | no | An analyzer recommendation's coverage. One of `available`, `known`, or `custom-candidate`. For an `available` or `known` rule, the cheapest coverage its findings gave. |
| `tool` | string | no | An analyzer recommendation's analyzer: for an `available` or `known` rule, the tool most of its findings of that coverage named, ties to the first in review order; for a `custom-candidate`, its tool. Each in its first spelling in review order. |
| `rule` | string | no | An analyzer recommendation's rule, in its first spelling in review order: an `available` or `known` recommendation is one rule ID, whatever tool its findings named, and a `custom-candidate` one pattern under one tool. |
| `tools` | array | no | An analyzer recommendation's findings counted by the coverage and tool they named; in a report upgraded from before version 10, one row of its own coverage and tool. |
| `repositories` | array | no | The repositories an analyzer recommendation's findings came from. |
| `evidence` | array | no | An analyzer recommendation's findings, each an object, or a synthesized one's finding references, each a string. |
| `type` | string | no | A synthesized recommendation's kind of change. One of `new-rule`, `strengthen-rule`, `remove-rule`, `consolidate`, `stop-flagging`, `start-flagging`, `new-analyzer`, `move-to-script`, or `flagged`. |
| `priority` | string | no | A synthesized recommendation's priority. One of `high`, `medium`, or `low`. |
| `target` | object | no | What a synthesized recommendation changes. |
| `title` | string | no | A synthesized recommendation's title, one line of at most 120 characters without quotes, backticks, `$`, backslashes, control characters, or the line separators U+0085, U+2028, and U+2029. |
| `change` | string | no | A synthesized recommendation's change, exactly what to add, change, or remove. |
| `rationale` | string | no | Why a synthesized recommendation is made. |

#### Reviewer count (`insights.recommendations[].reviewers[]`, `insights.synthesis.superseded[].recommendations[].reviewers[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `reviewer` | string | yes | The reviewer that raised the findings. |
| `model` | string | yes | The model it ran on, or `unknown` when its record names none. |
| `findings` | integer | yes | The recommendation's findings it raised. |
| `flagged_findings` | integer | yes | How many of them an open flag names. |
| `addressed` | integer or null | yes | How many of them a later review judged addressed; null in a report upgraded from before version 6 until it is regenerated. |
| `still_present` | integer or null | yes | How many of them a later review judged still present; null as `addressed` is. |

#### Analyzer tool count (`insights.recommendations[].tools[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `coverage` | string | yes | The coverage the findings gave. One of `available`, `known`, or `custom-candidate`. |
| `tool` | string | yes | The tool they named, in its first spelling in review order; matched without regard to case, so no two rows of one coverage name the same tool. |
| `findings` | integer | yes | How many of the recommendation's findings named it, at least 1; the rows together count every one. |

#### Covered finding (`insights.recommendations[].evidence[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `repository` | string | yes | The finding's repository, lowercase. |
| `pull_number` | integer | yes | Its pull request. |
| `review_version` | integer | yes | The review it was raised in. |
| `finding_id` | string | yes | Its ID in that review. |
| `path` | string | yes | Its file. |
| `line` | integer | yes | Its line. |
| `title` | string or null | yes | Its headline, or null when the record gives none. |

#### Decision (`insights.recommendations[].decision_history[]`, `insights.synthesis.superseded[].recommendations[].decision_history[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `decision` | string | yes | One of `accepted`, `rejected`, or `deferred`. |
| `decided_at` | string | yes | When it was recorded, as an ISO 8601 time. |
| `note` | string or null | yes | The user's reason, or null. |
| `resolved_flags` | array | yes | The flags this decision resolved. A decision is written before its flags are resolved, and rewritten to list only those resolved when the flag store fails partway. |

#### Recommendation target (`insights.recommendations[].target`, `insights.synthesis.superseded[].recommendations[].target`, `synthesis-result.recommendations[].target`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `repository` | string | with `path` | The repository whose guidance changes, one of the scope's; absent for a `new-analyzer` recommendation. |
| `path` | string or null | with `repository` | The guidance file to change, one of the repository's guidance files, or null when none fits and the change says where the guidance belongs. For a `consolidate` recommendation, the guidance file whose wording survives; for a `move-to-script` one, the script, validator, or test that takes the rule over, a repository-relative file that is no prose guidance and need not exist yet, in at most 260 characters free of quotes, backticks, `$`, backslashes, control characters, and the line separators U+0085, U+2028, and U+2029. |
| `merge` | array | when the recommendation is a `consolidate` one | The other guidance files of the repository a `consolidate` recommendation merges into `path`, at least one, each once; absent for every other type. |
| `analyzer` | object | no | A `new-analyzer` recommendation's rule, with no other field. |

#### Synthesis (`insights.synthesis`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `status` | string | yes | One of `pending`, `complete`, or `skipped`: the input is written and no result recorded, a result is recorded, or the range has no findings and no open flags in scope and nothing was written. |
| `input_sha256` | string or null | yes | The hash that seals the input and the context; null when skipped. |
| `input` | string or null | yes | The input file; null when skipped. |
| `prompt` | string or null | yes | The prompt file, in the synthesis's run under the temporary directory, which is removed once a result is recorded or a later report stages another; null when skipped. |
| `result` | string or null | yes | The one result file `synthesize` records, in the same run; null when skipped. |
| `previous_report` | string or null | yes | The previous period's report the input compares with, or null. |
| `recorded_at` | string or null | yes | When the result was recorded, as an ISO 8601 time; null until then. |
| `themes` | array | yes | The recorded result's themes; empty until one is recorded. |
| `mistakes` | array | yes | The recorded result's mistakes. |
| `persistent_patterns` | array | yes | The recorded result's persistent patterns. |
| `reviewer_effectiveness` | object or null | yes | The recorded result's reviewer effectiveness; null until one is recorded. |
| `comparison` | object or null | yes | The recorded result's comparison with the previous period, or null. |
| `categories` | array | yes | The recorded result's commentary on each category. |
| `custom_rule_patterns` | array | yes | The recorded result's custom-rule patterns. |
| `superseded` | array | yes | Each recorded synthesis a changed input replaced, oldest first. |

#### Superseded synthesis (`insights.synthesis.superseded[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `recorded_at` | string | yes | When it was recorded. |
| `input_sha256` | string | yes | The input it was recorded against. |
| `recommendations` | array | yes | Its synthesized recommendations, with their decisions; their IDs are never given again. |

#### Signals (`insights.signals`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `severity_drift` | array | yes | The strongest groups and ledger entries whose findings carry more than one severity: the most severities first, then the most findings. |
| `verdict_flips` | array | yes | The strongest pairs of consecutive reviews of one head commit whose verdicts differ, reading `APPROVED_WITH_FLAGGED` as the `CHANGES_REQUESTED` its reviewers reached: a flip between approval and requested changes first, then the most findings that differ. |
| `reviewer_disagreements` | array | yes | The strongest places where reviewers that share no source gave one head commit's findings different severities: the widest spread of severities first, then the most findings. |
| `guidance_overlaps` | array | yes | The strongest candidate pairs of rules from two guidance files that conflict or repeat each other: conflicts first, then the most similar. |
| `unsupplied_references` | array | yes | The first Markdown files a reviewer's guidance names that the reviewer is not given. |
| `counts` | object | yes | Keyed by each of the fields above, how many it found before it kept the strongest. |

#### Severity drift (`insights.signals.severity_drift[]`, `synthesis-input:severity-drift`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `kind` | string | no | On an input line only. One of `severity-drift`. |
| `id` | string | yes | `D` and its rank, from 1. |
| `basis` | string | yes | One of `group` or `ledger`: findings with the same repository, category, and headline, or a finding and its repeats. |
| `repository` | string | yes | The repository, lowercase. |
| `category` | string | yes | Its first finding's category. |
| `headline` | string | yes | Its first finding's headline. |
| `severity` | object | yes | Its findings keyed by severity, each a count; more than one severity. |
| `examples` | array | yes | Up to three findings, each `<severity> <reference>`, one of each severity first. |

#### Verdict flip (`insights.signals.verdict_flips[]`, `synthesis-input:verdict-flip`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `kind` | string | no | On an input line only. One of `verdict-flip`. |
| `id` | string | yes | `V` and its rank, from 1. |
| `repository` | string | yes | The pull request's repository, lowercase. |
| `pull_number` | integer | yes | The pull request. |
| `head_sha` | string | yes | The head commit both reviews reviewed. |
| `versions` | array | yes | The two review versions, earlier first. |
| `verdicts` | array | yes | Their verdicts, in the same order. |
| `differences` | array | yes | Up to ten findings the reviews held open whose severity or presence differs, each `<path>:<line> <before> -> <after> <references>`, `absent` for a review that did not hold it. |

#### Reviewer disagreement (`insights.signals.reviewer_disagreements[]`, `synthesis-input:reviewer-disagreement`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `kind` | string | no | On an input line only. One of `reviewer-disagreement`. |
| `id` | string | yes | `R` and its rank, from 1. |
| `repository` | string | yes | The pull request's repository, lowercase. |
| `pull_number` | integer | yes | The pull request. |
| `head_sha` | string | yes | The head commit the findings were raised on. |
| `path` | string | yes | The file. |
| `line` | integer | yes | The first finding's line; the others are joined to it through disagreeing pairs, each pair within three lines of one another, so a cluster may span more than three lines. |
| `reports` | array | yes | Up to five findings there, in place order, each `<severity> <reference> <source>`: a pair that disagrees is always among them, then one of each other severity. |

#### Guidance overlap (`insights.signals.guidance_overlaps[]`, `synthesis-input:guidance-overlap`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `kind` | string | no | On an input line only. One of `guidance-overlap`. |
| `id` | string | yes | `O` and its rank, from 1: conflicts first, then by similarity. |
| `repository` | string | yes | The repository both files belong to. |
| `relation` | string | yes | One of `conflict` or `duplicate`: the rules differ in a force word, a severity, or a number, or they agree. |
| `similarity` | number | yes | The share of their words the rules have in common, from 0 to 1, leaving out force words and numbers. |
| `differs` | array | yes | The force words, severities, and numbers only one of the rules has; empty for a duplicate. |
| `paths` | array | yes | The two files, in path order. |
| `lines` | array | yes | The line each rule starts on, in the same order. |
| `texts` | array | yes | Each rule's sentence on one line of at most 300 characters. |
| `reviewers` | array | yes | The reviewers given both files at the versions the rules' texts came from; a reviewer given another version of either file is not named. May be empty. |

#### Unsupplied reference (`insights.signals.unsupplied_references[]`, `synthesis-input:guidance-unsupplied`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `kind` | string | no | On an input line only. One of `guidance-unsupplied`. |
| `id` | string | yes | `U` and its number, from 1. |
| `repository` | string | yes | The repository. |
| `reviewer` | string | yes | The reviewer whose guidance names the file. |
| `path` | string | yes | The guidance file that names it. |
| `line` | integer | yes | The line that names it. |
| `reference` | string | yes | The Markdown file named, from the repository root. |

### Synthesis result

The result the analyst agent writes to the file the report's `synthesis.result` names, validated by `check_result` in `review_synthesis.py` against the context the report sealed, both by `synthesize --check` and when it is recorded. Its analysis is recorded in the report's `synthesis`, so the tables of its parts below state the report's too.

#### Result (`synthesis-result`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `schema_version` | integer | yes | One of `1`. |
| `input_sha256` | string | yes | The input's seal, copied from its `seal` line. |
| `themes` | array | yes | At most 10 high-level patterns. |
| `mistakes` | array | yes | At most 15 specific recurring mistakes. |
| `persistent_patterns` | array | yes | At most 5 patterns of findings later reviews judged still present. |
| `reviewer_effectiveness` | object | yes | Which reviewers helped most and least. |
| `comparison` | object or null | yes | The comparison with the previous period: null exactly when the input has no `previous` line. |
| `recommendations` | array | yes | At most 12 recommendations, titles distinct ignoring case. |
| `categories` | array | yes | One entry for each analyzed category, no more. |
| `custom_rule_patterns` | array | yes | At most 15 patterns that place every custom-candidate rule in exactly one; empty when there are none. |

#### Synthesized recommendation (`synthesis-result.recommendations[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `type` | string | yes | One of `new-rule`, `strengthen-rule`, `remove-rule`, `consolidate`, `stop-flagging`, `start-flagging`, `new-analyzer`, `move-to-script`, or `flagged`. |
| `priority` | string | yes | One of `high`, `medium`, or `low`. |
| `target` | object | yes | An analyzer rule for `new-analyzer`; a repository, the surviving guidance file, and the files it merges for `consolidate`; a repository and the script that takes the rule over for `move-to-script`; a repository and guidance file for every other type. |
| `title` | string | yes | One line of at most 120 characters without quotes, backticks, `$`, backslashes, control characters, or the line separators U+0085, U+2028, and U+2029. |
| `change` | string | yes | Exactly what to add, change, or remove, at most 2000 characters. |
| `rationale` | string | yes | Why, at most 1500 characters. |
| `evidence` | array | yes | At most 10 finding references from the input. |
| `flags` | array | yes | The distinct open flags it addresses; a `flagged` one names at least one, and every other names evidence, flags, or both. |

#### Theme (`synthesis-result.themes[]`, `insights.synthesis.themes[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `theme` | string | yes | The pattern, at most 300 characters. |
| `count` | integer | yes | How many findings show it, at least 1. |
| `examples` | array | yes | 1 to 3 finding references. |
| `areas` | array | yes | The paths or domains it touches. May be empty. |

#### Mistake (`synthesis-result.mistakes[]`, `insights.synthesis.mistakes[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `mistake` | string | yes | The mistake, at most 300 characters. |
| `count` | integer | yes | How many findings show it, at least 1. |
| `severity` | object | yes | Its findings keyed by severity, each a positive count. |
| `examples` | array | yes | 1 to 3 finding references. |

#### Persistent pattern (`synthesis-result.persistent_patterns[]`, `insights.synthesis.persistent_patterns[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `pattern` | string | yes | The pattern, at most 300 characters. |
| `count` | integer | yes | How many findings show it, at least 1. |
| `likely_reason` | string | yes | Why the findings are likely left, at most 1500 characters. |
| `examples` | array | yes | 1 to 3 finding references. |

#### Reviewer effectiveness (`synthesis-result.reviewer_effectiveness`, `insights.synthesis.reviewer_effectiveness`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `most_useful` | string | yes | The reviewer whose findings helped most. |
| `least_useful` | string | yes | The reviewer whose findings helped least. |
| `false_positive_candidates` | array | yes | Findings or rules that may be noise. May be empty. |

#### Comparison (`synthesis-result.comparison`, `insights.synthesis.comparison`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `persistent` | array | yes | Themes in both periods. |
| `new` | array | yes | Themes only in this one. |
| `resolved` | array | yes | Themes only in the previous one. |
| `previous_recommendations` | array | yes | An assessment of previous recommendations. |

#### Previous recommendation assessed (`synthesis-result.comparison.previous_recommendations[]`, `insights.synthesis.comparison.previous_recommendations[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `id` | string | yes | A previous period's synthesized recommendation the input lists. |
| `assessment` | string | yes | Whether this period's findings suggest it worked, at most 1500 characters. |

#### Category commentary (`synthesis-result.categories[]`, `insights.synthesis.categories[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `category` | string | yes | An analyzed category, given once. |
| `topics` | array | yes | 1 to 5 concrete topics within it. |
| `assessment` | string | yes | What its findings show and what should change, at most 1500 characters. |
| `addressed_by` | array | yes | Titles of the result's recommendations that act on it. May be empty. |
| `findings` | array | yes | For a category of five findings or fewer, an assessment of exactly each of its findings; empty for a larger one. |

#### Topic (`synthesis-result.categories[].topics[]`, `insights.synthesis.categories[].topics[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `topic` | string | yes | The topic, at most 300 characters. |
| `count` | integer | yes | How many findings it covers, at least 1. |
| `examples` | array | yes | 1 to 3 finding references. |

#### Finding assessment (`synthesis-result.categories[].findings[]`, `insights.synthesis.categories[].findings[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `ref` | string | yes | One of the category's findings, as `owner/repo#pull vN F001`. |
| `assessment` | string | yes | Whether it is valid, noise, or a gap, and what follows, at most 1500 characters. |

#### Custom-rule pattern (`synthesis-result.custom_rule_patterns[]`, `insights.synthesis.custom_rule_patterns[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `pattern` | string | yes | The pattern, at most 300 characters. |
| `rules` | array | yes | The custom-candidate rules it groups, as `<tool> <rule>`, matched ignoring case; at least one. |
| `assessment` | string | yes | Whether a custom rule is worth writing for it, at most 1500 characters. |
| `addressed_by` | array | yes | Titles of the result's recommendations that act on it. May be empty. |

### Synthesis input

The analyst agent's input, `synthesis-input.jsonl` beside the report: JSON Lines, one object per line, each naming what it is in `kind`, a `seal` line first. `prepare` in `review_synthesis.py` writes it with its context whenever the report is written with a synthesis to run, and no reader validates it: the agent reads a copy of it in the synthesis's run, and `synthesize` checks only that it still matches the seal. Each table below states one kind of line, under the heading path `synthesis-input:<kind>`, and is checked against the inputs the reports above wrote. The prompt in the run, `synthesis-prompt.md`, is the agent's task as Markdown and holds no fields.

#### Seal line (`synthesis-input:seal`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `kind` | string | yes | One of `seal`. |
| `input_sha256` | string | yes | The hash of every line after this one and of the context, which the result repeats. |

#### Totals line (`synthesis-input:totals`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `kind` | string | yes | One of `totals`. |
| `start` | string | yes | The range's first day. |
| `end` | string | yes | Its last day. |
| `repositories` | array | yes | The repositories analyzed. |
| `records` | integer | yes | The records reviewed in the range. |
| `findings` | integer | yes | The findings analyzed. |
| `severity` | object | yes | The findings keyed by severity, each a count. |
| `categories` | object | yes | The findings keyed by category, each a count. |
| `sources` | object | yes | The findings keyed by the reviewer source that raised them, each a count. |

#### Guidance line (`synthesis-input:guidance`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `kind` | string | yes | One of `guidance`. |
| `repositories` | object | yes | Keyed by repository, each the sorted guidance files of its own its repository-scoped reviewers were built from, empty for one reviewed only by a generic reviewer or by reviewers read from another checkout (`reviewer_root`). |

#### Guidance file line (`synthesis-input:guidance-file`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `kind` | string | yes | One of `guidance-file`. |
| `repository` | string | yes | The repository. |
| `path` | string | yes | One of its guidance files, at one version: a file the reviewers' records pinned at different hashes has a line for each. |
| `role` | string | yes | One of `prose` or `code`: a guidance document, or a script, manifest, or test, listed by path only. |
| `reviewers` | array | yes | The reviewers whose latest record was built from this version of it. |
| `status` | string | yes | One of `included`, `listed`, `too-large`, `over-budget`, or `unavailable`: its text is given, it is a `code` file, its text is past the file limit, past what the input has left, or no checkout copy matches the hash the reviewer's record pinned. |
| `content` | string or null | yes | Its text as the reviewers were given it when `status` is `included`, otherwise null. |

#### Previous period line (`synthesis-input:previous`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `kind` | string | yes | One of `previous`. |
| `start` | string | yes | The previous period's first day. |
| `end` | string | yes | Its last day, at most seven days before this range starts. |
| `category_counts` | object | yes | Its findings keyed by category, each a count. |
| `themes` | array | yes | Its recorded themes. |
| `recommendations` | array | yes | Its synthesized recommendations with their decisions. |

#### Previous recommendation (`synthesis-input:previous.recommendations[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `id` | string | yes | Its ID. |
| `type` | string | yes | Its type. |
| `target` | string | yes | Its target, as `owner/repo:<file>`, a consolidation's files joined by `+` with the surviving one first, or `analyzer <coverage> <tool> <rule>`. |
| `title` | string | yes | Its title. |
| `decision` | string | yes | Its latest decision. |

#### Category line (`synthesis-input:category`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `kind` | string | yes | One of `category`. |
| `category` | string | yes | An analyzed finding category. |
| `count` | integer | yes | Its findings. |
| `findings` | array | no | Every one of its findings, given only for a category of five findings or fewer. |

#### Category finding (`synthesis-input:category.findings[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `ref` | string | yes | The finding, as `owner/repo#pull vN F001`. |
| `severity` | string | yes | Its severity. |
| `headline` | string | yes | Its title, or its body, on one line of at most 120 characters. |
| `path` | string | yes | Its file. |
| `line` | integer | yes | Its line. |
| `source` | string | yes | The reviewer source that raised it. |
| `outcome` | string | yes | The latest disposition a later review gave it, or `unjudged`. |
| `body` | string | yes | Its body on one line of at most 600 characters. |

#### Custom-rule line (`synthesis-input:custom-rule`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `kind` | string | yes | One of `custom-rule`. |
| `rule` | string | yes | A custom-candidate rule, as `<tool> <rule>` in its first spelling in review order. |
| `count` | integer | yes | Its findings. |
| `examples` | array | yes | Up to two findings, each its reference and headline. |

#### Group line (`synthesis-input:group`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `kind` | string | yes | One of `group`. |
| `group` | string | yes | The group's number in rank order, `G001` first. |
| `repository` | string | yes | The repository its findings share. |
| `category` | string | yes | The category they share. |
| `headline` | string | yes | Its first finding's headline, which its findings share ignoring case and everything but letters. |
| `count` | integer | yes | Its findings. |
| `severity` | object | yes | Its findings keyed by severity, each a count. |
| `sources` | object | yes | Its findings keyed by the reviewer source that raised them, the five most common, each a count. |
| `outcomes` | object | yes | Its findings keyed by their latest later disposition, or `unjudged`, each a count. |
| `flagged` | integer | yes | How many of its findings an open flag names. |
| `paths` | array | yes | Its three most common files, each with its count. |
| `analyzers` | array | yes | The analyzer rules reviewers said could catch its findings, as `<coverage> <tool> <rule>`. May be empty. |
| `examples` | array | yes | Its first two findings. |

#### Group example (`synthesis-input:group.examples[]`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `ref` | string | yes | The finding's reference. |
| `line` | integer | yes | Its line. |
| `body` | string | yes | Its body on one line of at most 240 characters. |

#### Remaining groups line (`synthesis-input:remaining`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `kind` | string | yes | One of `remaining`. |
| `repository` | string | yes | The repository of the groups beyond the 150 shown in full. |
| `category` | string | yes | Their category. |
| `groups` | integer | yes | How many groups it summarizes. |
| `findings` | integer | yes | Their findings. |
| `severity` | object | yes | Their findings keyed by severity, each a count. |
| `headlines` | array | yes | The first eight groups' headlines, each cut to 80 characters. |

#### Flag line (`synthesis-input:flag`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `kind` | string | yes | One of `flag`. |
| `id` | string | yes | An open flag on the scope's repositories or on none. |
| `category` | string | yes | Its category. |
| `created` | string | yes | The day it was recorded, as `YYYY-MM-DD`. |
| `in_range` | boolean | yes | Whether it was recorded within the range. |
| `repository` | string or null | yes | The repository it names, lowercase, or null. |
| `pull_number` | integer or null | yes | The pull request it names, or null. |
| `finding` | string or null | yes | The reference of the finding it names, in the range or not, or null when it names none. |
| `body` | string | yes | Its body on one line of at most 1500 characters. |

### Synthesis context

What `synthesize` checks a result against, `synthesis-context.json` beside the report, written with the input and sealed with it. The agent never reads it, and no reader validates it beyond the seal.

#### Context (`synthesis-context`)

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `refs` | array | yes | Every finding reference the input gives: each analyzed finding's, and each one an open flag names. |
| `open_flags` | array | yes | The IDs of the input's flag lines. |
| `guidance` | object | yes | Keyed by repository, each its guidance files, as the guidance line gives them. |
| `previous_recommendations` | array or null | yes | The previous period's synthesized recommendation IDs, or null without a previous line. |
| `categories` | object | yes | Keyed by analyzed category, each its findings' references when it has five or fewer, otherwise null. |
| `custom_rules` | array | yes | The custom-rule lines' rules, sorted. |
