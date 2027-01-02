# Lessons

This catalogue records the design patterns the repository learned from the defects and drift found after a change
merged, and, under [Prompt patterns](#prompt-patterns), from the times an agent had to be set right because a prompt
left something out. Each pattern states a rule, the mechanism that applies it, the guard that refuses a violation, and
the forms a violation takes, so a contributor or agent learns which rule to follow, which helper to call, and what to
search for, not which issues happened.

## Using the catalogue

A defect or drift found after merge is an instance of a pattern. The pull request that fixes it cites the pattern it
violated and runs that pattern's **Search for** across the repository, fixing each mechanical hit and filing the rest,
or, when no pattern covers it, adds one here, as [Validation](implementing-changes.md#validation) in the implementation
profile and the release procedure in [releasing.md](releasing.md) say. Every such fix leaves a regression test; it
leaves a guard only for a class that has escaped at least twice or one that reaches a user, so a pattern may name the
reason under **No guard** instead. A fix that adds a mechanism or a guard adds it to its pattern.

Each pattern is a `###` heading under [Patterns](#patterns), or, for a pattern of the prompts that do the work, under
[Prompt patterns](#prompt-patterns), that names it. A `###` heading under any other `##` heading, a misspelled or
closing-hash `## Prompt patterns` included, is no pattern, and nothing checks it. A pattern's heading is followed by
these fields, each a list item of its own:

- **Rule:** the pattern, in one sentence.
- **Why:** the behavior it protects, in a line.
- **Prompt:** a prompt pattern's alone, and required there: each place its instruction lives, in a code span by its
  path from the repository root, a Markdown file's heading by its fragment, `<path>#<fragment>`, such as a step of a
  skill, a reviewer's instructions, or a skill whose description it concerns.
- **Use:** the mechanism that applies the rule, each in a code span as a module and a name it binds,
  `<module>:<name>`, or a name one of its classes binds, `<module>:<class>.<name>`, the form `pkgutil.resolve_name`
  reads. The module is importable from the repository root, such as `deployer.config`, or from one skill's or
  repository skill's `scripts`, such as `json_reader` in skill-core's, the directories a part of the repository puts
  on `sys.path`; a module name more than one of them holds is ambiguous and fails.
- **Guard:** each guard that refuses a violation, in a code span by its path from the repository root: a test, which a
  validation policy is too, by its test ID, `<path>::<test>`, `<path>::<class>`, or `<path>::<class>::<test>`; a step
  of a skill, `<path>/SKILL.md#<fragment>`, by the fragment GitHub gives its heading; a workflow,
  `.github/workflows/<file>`; or an evaluation scenario, `tests/fixtures/skill-evals/<skill>/<scenario>`, by its
  folder, which a row of [skill-evaluations.md](skill-evaluations.md) records. evaluate-skill runs a scenario on
  models before a pull request, never validation, so it guards a prompt only when its gate is run.
- **No guard:** in place of **Guard**, the reason no guard refuses a violation yet, and what holds the rule instead.
- **Search for:** the forms a violation takes, each in a code span a reader can search for, with the context that
  tells a violation from an innocent use.
- **Caught by:** optional, and a prompt pattern's alone: what found the misses, such as continuous integration,
  review-prs, an evaluation, an outside pass, or the maintainer.
- **Examples:** optional, issues or pull requests that show the pattern. They illustrate it; nothing counts them.

`lessons_ledger_problems` in `tests/validation/markdown_links.py` fails a pattern that states no **Rule** or **Why**, a
prompt pattern that states no **Prompt**, a pattern of code that states a **Prompt** or a **Caught by**, a pattern that
names no **Search for** form, names neither a **Guard** nor a **No guard** reason, even when it names a mechanism under
**Use**, or names both a guard and a reason, and each prompt, mechanism, or guard that does not resolve, so one renamed
or removed fails validation until its pattern follows it.

## Patterns

### A failure is never read as absence

- **Rule:** A reader that cannot tell whether something is there reports that it could not tell, never that it is
  absent or that nothing was wrong.
- **Why:** An unreadable path, a failed command, or a git error read as "not found" otherwise reads as a clean pass.
- **Use:** `file_presence:is_present`, which tells a file, nothing, a link to nothing included, and something else
  apart, and lets a stat that fails with anything but "not found" through as the error the stat raised;
  `file_presence:is_directory`, which answers the same for a folder; `file_presence:read_regular` and
  `file_presence:read_regular_text`, which read a file only once they know it is one, so a FIFO in its place is
  refused, never opened and waited on; `file_presence:refusal_reason` and
  `file_presence:require`, which name a file or folder a caller needs as missing, of another kind, or not examinable,
  never the last two as missing; `file_presence:is_there`, which a reader asks in place of exists, whether anything it
  meets is at a path, a link to nothing read as nothing there; `file_presence:is_occupied`, in place of lexists,
  whether anything takes a path's place, a link to nothing included, which a writer asks before it creates there and
  a reader asks where its question is whether the place is taken, as `msbuild_evaluation:Evaluation.exists` asks
  for MSBuild's Exists(), `msbuild_reader:msbuild_file_exists` for its search for a file above a project inside the
  examined tree and `msbuild_reader:exists_above_tree` for the folders above the tree, and
  `msbuild_evaluation:Evaluation.import_file` for an Import, each one of MSBuild's File.Exists lookups;
  `file_presence:matching`, which lists what a glob pattern matches but raises for a folder it cannot list;
  `review_io:require_folder_above`, which a reader that answers nothing there with an empty store asks first, since a
  path below a file or a link to nothing is reported as nothing there; `link_probe:is_link_or_junction`, which lets the error of an unreadable path through; and
  `deployer.source_ref:TagsUnreadable`, which keeps git's reason when the tags cannot be read; and git's found,
  absent, and could-not-tell lookups, `git_client:GitClient.rev_parse_paths` for a path query,
  `git_client:GitClient.commit_of` for a ref, `git_client:GitClient.ref_commit` for a ref by its full name alone,
  `git_client:GitClient.file_at` for a file at a commit, and
  `git_client:GitClient.quiet_output` for any command run quiet, each None only for what git reports as absent.
- **Guard:** `tests/validation/python_checks.py::PythonChecksPolicies::test_file_presence_is_the_one_reader_of_absence`,
  which refuses every presence predicate however its answer is used, a refusal a file_presence test given
  other_is_absent=True reaches on its False, a glob, a walk or a removal that passes over its errors, and a handler
  that answers a failed stat, listing, or read with nothing, outside file_presence unless its module states why,
  `skills/ejryan89-skill-core/scripts/test_file_presence.py::RefusalReasonTests`,
  `tests/deployer/test_invariants.py::TreeStateTests::test_a_folder_that_cannot_be_listed_fails_the_state_and_a_root_nothing_is_at_holds_nothing`,
  which holds the deployer harness's walk, in the tests that policy leaves out, to failing on a folder it cannot list,
  `skills/ejryan89-skill-core/scripts/test_file_presence.py::MatchingTests`,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_no_git_exit_status_is_read_outside_the_client`,
  which refuses a git exit status read outside the git client unless its module states why,
  `skills/ejryan89-skill-core/scripts/test_git_client.py::ThreeAnswerTests`,
  `skills/audit-skill/scripts/test_skill_inventory.py::LocateTests::test_a_checkout_git_cannot_read_fails_naming_git_instead_of_searching_no_repository`,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_link_probe_is_the_one_link_test`,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_no_process_runner_result_is_discarded_unchecked`,
  `tests/tools/test_mutation_gate.py::test_a_failed_or_timed_out_coverage_step_names_the_step_and_its_output`,
  `tests/tools/test_mutation_gate.py::test_a_run_file_of_another_kind_is_refused_never_read_as_one_the_job_never_wrote`,
  `tests/deployer/test_deploy_at.py::DeployAtTests::test_a_pin_whose_tags_git_cannot_read_is_refused_with_gits_reason`,
  `tests/deployer/test_deploy_at.py::RefValidationTests::test_only_gits_quiet_answer_is_a_ref_that_names_no_commit`,
  `skills/ejryan89-skill-core/scripts/test_file_presence.py::FilePresenceTests::test_a_stat_that_fails_with_anything_but_not_found_reaches_the_caller`,
  `skills/ejryan89-skill-core/scripts/test_file_presence.py::EveryHelperTests`,
  `tests/deployer/test_presence_reads.py::PresenceReadTests`,
  `tests/deployer/test_state_files.py::ReaderTests::test_a_state_file_whose_stat_fails_is_refused_with_the_reason_not_read_as_absent`,
  `skills/ejryan89-code-review-core/scripts/test_review_source.py::SearchErrorTests`,
  `skills/ejryan89-code-review-core/scripts/test_review_io.py::RequireFolderAboveTests`,
  `tests/malformed_input/test_faults_unreadable.py::test_each_command_refuses_a_file_it_reads_that_it_cannot_read`,
  `tests/validation/shell_targets.py::ShellTargetsPolicies::test_no_shell_presence_test_reads_another_kind_as_missing`,
  which refuses a test of a file's presence or kind in a skill's Bash script whose False reaches a FAILED line, where
  update-coding-agent-skills' update script names what is there through its own presence function, which its exit
  suite runs with a folder, a link to nothing, and a link loop in deploy.py's place,
  `tests/malformed_input/test_faults_directory.py::test_each_command_refuses_a_directory_in_a_file_s_place`,
  `tests/malformed_input/test_faults_special.py::test_each_command_refuses_a_fifo_in_a_file_s_place_without_opening_it`,
  `tests/malformed_input/test_faults_folder.py::test_each_command_refuses_a_file_in_a_folder_s_place_and_keeps_it`,
  `tests/malformed_input/test_faults_missing.py::test_each_command_refuses_a_missing_file_it_reads`,
  `tests/malformed_input/test_faults_stat.py::test_each_command_refuses_a_file_whose_stat_fails`, and
  `tests/malformed_input/test_faults_programs.py::test_each_command_refuses_a_git_or_gh_that_fails`,
  which run every command each area's driver table drives, with a file it reads unreadable, a directory, a FIFO, missing,
  or unstatable, with a regular file in the place of a folder the driver names, and with git exiting 128, git
  timing out, and gh failing, and fail a run that exits 0 or never names what failed,
  `tests/malformed_input/test_faults_later_skills.py::test_each_command_says_what_failed_and_what_it_had_changed`,
  `tests/malformed_input/test_faults_later_repository.py::test_each_command_says_what_failed_and_what_it_had_changed`,
  `tests/malformed_input/test_faults_later_builders.py::test_each_command_says_what_failed_and_what_it_had_changed`, and
  `tests/malformed_input/test_faults_later_tools.py::test_each_command_says_what_failed_and_what_it_had_changed`,
  which fail each git command of a run after the first alone and hold the run to naming git's reason even where it exits
  0, since a command read as nothing to report ends as one that found nothing; a command a table names in NOT_RUN, with its reason, is not run, and
  `tests/malformed_input/test_faults.py::test_every_command_of_every_entry_point_is_driven_or_named_not_run` fails a
  command neither driven nor named
- **Search for:** `returncode == 0` or `returncode != 0` beside a `git` or `gh` command outside `git_client.py` and
  `github_client.py`, including a git the deployer runs through `platform_support.run_tool`, which reaches
  `GitClient` only through a runner over `run_tool`; `except GitError:` followed by `return None` or `return False`; `except OSError:` followed by
  `return False`, `return None`, or `return []`; `rg -n "if not \w+(\.\w+)*\.(is_file|exists)\(\):\s*$" -A1`
  followed by a `return None`, `return []`, or `return False`, where `is_present` should probe, and its expression
  form, `... if path.is_file() else None`, its loop forms, `if not path.is_file(): continue` and
  `while not path.is_dir():`, its return forms, `return path.exists()` and `if path.is_file(): return path`
  falling through to `return None` or the end of the function, its parenthesised form,
  `if not (path.is_file() and ...): continue`, its filter forms,
  `[e for e in entries if e.is_file()]`, `any(p.exists() for p in paths)`, and `filter(os.path.isfile, paths)`,
  and an emptiness check that passes a folder it cannot stat by, `path.exists() and any(path.iterdir())`; a
  `glob` or `rglob`, which matches nothing in a folder it cannot list from Python 3.15, an `os.walk` with no
  `onerror`, and an `rmtree(ignore_errors=True)` or `TemporaryDirectory(ignore_cleanup_errors=True)`, which reads a
  folder it could not remove as gone; `exists()`, `is_file()`, `is_dir()`, `os.path.exists`, `os.path.lexists`,
  `os.path.isfile`, or `os.path.isdir` anywhere a False must mean nothing is there, since from Python 3.14 each
  returns False on every `OSError`, and `lexists` on a `ValueError` too; a refusal worded as missing on a search,
  `next((p for p in paths if not P), None)`, or after `if P: return p`, where `P` is such a predicate or a
  `file_presence` test given `other_is_absent=True`, raised or recorded as a report, as
  `dotnet-dependencies` recorded an Import naming a folder as one whose file is not found, and its spread form, a
  collection one function keeps by such a test whose caller refuses a name missing from it, as
  `tools/mutation_gate.py`'s `run_files` dropped a folder named as a run file and the join then said the job wrote
  none; `if not result.stdout`
  read as nothing found; `len(lines) != ` beside a successful git answer followed by `return None`; two branches
  that catch the same `GitError` and read its kinds differently; a function given a new `raise GitError` whose
  callers are not each read for where the error goes, one that catches it on one branch and lets it escape on
  another among them; `returncode != 0` followed by `return None` where git's error is an answer about a place
  other than absence, such as a start inside a git directory, which has no work tree to show; `.wait()` or a
  `returncode` of a command that reports a per-file error on stderr and goes on, such as `git grep`, read as the whole
  answer with its stderr unread, where `status not in {0, 1}` makes an exit 1 with an error "no match"; in a shipped
  `.sh`, `rg -n '\$\(git |git .*\| *tr ' skills --glob '*.sh'`, a git answer taken through a command substitution or a
  pipeline whose status no branch reads, which a script without `set -e` reads as an empty answer, and a
  `rev-parse --verify --quiet` whose exit 1 is not told from any other failure; in a shipped `.sh`,
  `rg -n '(\[\[?|test) +! +-[a-zA-Z] ' skills --glob '*.sh'` before a FAILED line, a folder, a link to nothing, or a
  path a stat cannot examine named as missing; `read_text(`, `read_bytes(`, or `open(` of a path the user, the
  repository, or an earlier step gives, where nothing first says the path is a regular file, which waits for as long as
  nothing writes to a FIFO in the file's place, and where `read_regular` should read;
  `rg -nU "except FieldError:\n\s+return None" -g '*.py' .`, or another
  error of a field or a shape, where the caller maps the None to a verdict, as a malformed answer once made a reviewed
  pull request stale, but not where None is the safe answer, such as a lock that may still be held.
- **Examples:** #1320, #1365, #1599, #1601, #1887, #1888, #2090, #2091, #2131, #2133, #2182, #2185, #2205, #2218, #2236,
  #2245, #2727, #2301, #3185, #3380

### Evidence that was never produced is never a pass

- **Rule:** A guard, gate, verdict, count, or measurement whose evidence never existed reports that case apart from a
  pass.
- **Why:** A step that never ran, a listing that failed, or an empty input otherwise reads as everything checked and
  nothing found.
- **Use:** `conditions:MissingEvidence`, `deployer.discovery:ListingError`, `tools.skill_evals_results:kept_models`,
  the models whose committed results row a write keeps because no record of theirs counted,
  `tests.validation.validation_support:nothing_read`, the line a validation policy whose filter kept none of the files
  it reads returns, and `tests.validation.workarounds:empty_listing_problems`, which holds each such policy to it
- **Guard:** `skills/ejryan89-code-review-core/scripts/test_review_pipeline.py::test_finalize_refuses_a_result_the_guard_never_claimed_with_nothing_recorded`,
  `tests/validation/test_workarounds.py::test_a_policy_that_passes_an_empty_listing_is_refused`,
  `tests/tools/test_skill_evals.py::EvaluateTests::test_a_write_keeps_the_committed_row_of_a_model_no_record_of_which_counted`,
  `tests/tools/test_skill_evals.py::EvaluateTests::test_a_write_in_which_no_record_counted_keeps_every_committed_row`,
  `tests/tools/test_mutation_gate.py::SummaryFixtures::test_a_not_reached_mutant_is_said_to_run_in_no_suite_only_where_every_suite_was_measured`,
  `skills/audit-ai-config/scripts/test_audit_ai_config.py::test_a_repository_whose_files_show_nothing_says_the_checks_did_not_run`,
  `.claude/skills/evaluate-skill/SKILL.md#5-read-the-sampled-transcript`
- **Search for:** `rg -n "os\.walk\(" | rg -v onerror`, a walk that skips what it cannot read; `if not <input>:`
  followed by `return True` or `return 0`; a count, verdict, or summary computed over a list that is empty because its
  step never ran; a skill-evaluation scenario that holds `no_finding_above` and no `verdict`, which the unscoped form
  needs, while a `no_finding_above` that names its `source` is accepted in place of one; `"timeout"` in a hook
  of `.claude/settings.json` whose program has no bound of its own below it, or reads a part of its input more than
  once per level of nesting, as `for _ in range(2)` over a child does; in `update.sh`, a `git_quiet` lookup whose
  quiet no (status 1) skips a list of commits rather than printing an `UNLISTED` line, and a `log_lines` range whose
  start is a stand-in that makes it empty, such as origin's own tip.
- **Examples:** #1443, #1462, #1603, #1805, #1821, #1824, #1854, #2432, #2203, #2735, #3687

### Evidence a store records leaving out is withheld, not missing

- **Rule:** A reader of a store that records what it leaves out, and why, reads that record before calling an absent
  file missing: a file the record names is reported with its reason and judged another way, a file it records holding
  at another path is read there, and only a file it names neither way is missing.
- **Why:** Without the record, a deliberate exclusion either fails the run as missing evidence or, softened to skip
  every absent file, hides a file that should have been there.
- **Use:** `conditions:snapshot_exclusions`, `conditions:snapshot_held`
- **Guard:** `.claude/skills/review-repository/scripts/test_review_repository.py::SnapshotTests::test_a_changed_script_the_snapshot_excludes_opens_the_route_with_its_reason_and_the_rest_still_run`,
  `.claude/skills/review-repository/scripts/test_untested_functions.py::ConditionTests::test_a_changed_script_the_snapshot_records_as_excluded_opens_the_route_for_review_from_the_diff`,
  `.claude/skills/review-repository/scripts/test_review_repository.py::SnapshotTests::test_a_changed_script_and_its_suite_in_an_agent_folder_are_read_where_the_snapshot_holds_them`,
  `skills/audit-skill/scripts/test_review_input.py::FolderTests::test_a_skill_file_whose_path_the_diff_reader_refuses_opens_the_route_naming_it`
- **Search for:** `rg -n "\.(is_file|exists)\(\)" .claude/skills/review-repository/scripts`, a condition testing a
  snapshot path without `snapshot_exclusions`; a glob over the snapshot for paths its exclusions always leave out, such
  as an instruction or settings file under `.claude/`; a read of a code file kept in an agent folder, such as a
  repository skill's script, at its own path rather than where `snapshot_held` places it.
- **Examples:** #1918

### A failure is reported as itself

- **Rule:** A failure names its own cause and the step that stopped, and ends with the exit code its contract gives
  it, never a neighbour's message, a traceback, or a generic code.
- **Why:** A failure reported as another one sends its reader to fix the wrong thing, and a caller that reads exit
  codes takes the wrong branch.
- **Use:** `console:run_main`, `console:failed_line`, `skill_roots:MissingSibling`, `git_client:GitError.origin_failed`,
  which tells a remote's failure from one of the local repository or of a git that never ran, given the git directory
  `git_client:GitClient.common_git_directory` names, so a fault git names only by a path inside a git directory of
  any name is the local repository's;
  `path_containment:resolved_path`, which follows a path taken from input or the environment and leaves a symbolic link
  loop to the caller's own refusal, and `path_containment:strictly_resolved_path`, its strict counterpart, which raises
  OSError on a loop; `flat_text:reason_line`, what a failed command printed as its reason on one bounded line, or ""
  so the caller names the exit code; `process_exit:stated_exit`, that exit code as a message gives it, with the signal
  or the Windows status beside a number that is no program's own exit; an entry point states its codes in its
  docstring's exit table, in the form "Script results" in the skill contract settles.
- **Guard:** `tests/malformed_input/test_malformed_input.py::test_failure_names_a_write_before_a_refusal_an_escape_and_an_undocumented_acceptance`,
  `tests/validation/skill_grants.py::SkillGrantsPolicies::test_skill_markdown_names_every_status_line_its_scripts_print`,
  `tests/tools/test_mutation_gate.py::CoverageReachFixtures::test_no_data_is_read_as_reaching_nothing_only_from_coverage_json_exiting_1_with_that_message_alone`,
  `skills/repo-cleanup/scripts/test_repo_cleanup.py::SyncTests::test_each_stop_is_returned_as_the_state_it_stopped_in_never_read_back_from_the_lines`,
  `skills/repo-cleanup/scripts/test_repo_cleanup_stops.py::StopAndRefusalTests::test_a_branch_a_stopped_apply_never_offered_is_refused_and_the_stop_outlasts_later_commands`,
  `tests/validation/exit_tables.py::ExitTablePolicies::test_each_entry_point_s_exit_table_names_exactly_the_codes_it_can_exit_with`,
  `tests/malformed_input/test_faults_programs.py::test_each_command_refuses_a_git_or_gh_that_fails`,
  `tests/malformed_input/test_faults_later_skills.py::test_each_command_says_what_failed_and_what_it_had_changed`,
  `tests/malformed_input/test_faults_later_repository.py::test_each_command_says_what_failed_and_what_it_had_changed`,
  `tests/malformed_input/test_faults_later_builders.py::test_each_command_says_what_failed_and_what_it_had_changed`, and
  `tests/malformed_input/test_faults_later_tools.py::test_each_command_says_what_failed_and_what_it_had_changed`,
  which fail a later git command, or fill the disk before a later change, and hold a refusal to naming each file the run
  had already changed,
  `tests/deployer/test_verify.py::ConverseTests::test_a_codex_answer_json_reader_refuses_fails_the_listing_at_once_never_as_a_timeout`,
  `skills/audit-ai-config/scripts/test_mcp_handshake.py::HandshakeTests::test_a_response_json_reader_refuses_fails_naming_the_refusal_at_once_never_as_a_timeout`,
  `skills/ejryan89-skill-core/scripts/test_json_reader.py::AnswersRequestTests::test_a_response_nested_past_the_recursion_limit_is_told_by_its_id_wherever_the_id_stands`,
  `skills/ejryan89-skill-core/scripts/test_json_reader.py::AnswersRequestTests::test_a_request_id_is_a_number_equal_to_it_whatever_its_spelling_and_nothing_else`,
  `tests/tools/test_skill_evals.py::EvaluateTests::test_a_results_file_that_cannot_be_written_fails_by_name_after_the_run_is_judged`,
  `tests/tools/test_runtime_changelogs.py::MainTests::test_a_summary_that_cannot_be_appended_to_fails_by_name_after_the_findings`,
  `skills/ejryan89-skill-core/scripts/test_git_client.py::test_a_fetch_that_failed_in_the_local_repository_is_not_the_remote_s_failure`,
  `skills/update-coding-agent-skills/scripts/test_remote_refs.py::test_a_fetch_that_fails_in_the_clone_is_a_failed_line_never_origins_failure`,
  `skills/update-coding-agent-skills/scripts/test_remote_refs.py::test_a_fetch_that_fails_in_a_separate_git_directory_is_a_failed_line`,
  `skills/ejryan89-skill-core/scripts/test_git_client.py::test_a_fault_named_inside_the_git_directory_the_caller_names_is_local`,
  `skills/dotnet-format/scripts/test_dotnet_format_targets.py::ResolveTests::test_a_git_that_could_not_fetch_fails_by_name_never_as_a_failed_fetch`,
  `skills/dotnet-format/scripts/test_dotnet_format_targets.py::ResolveTests::test_a_failed_git_command_fails_with_the_reason_git_gave`,
  `skills/audit-skill/scripts/test_skill_inventory.py::InventoryTests::test_markdown_the_skill_loads_that_is_not_utf8_is_unreadable_and_fails_the_inventory`,
  `skills/ejryan89-skill-core/scripts/test_skill_roots.py::SkillsDirectoryHoldingTests::test_a_symbolic_link_loop_is_compared_as_written`,
  `skills/dotnet-dependencies/scripts/test_dependency_graph.py::PresenceReadTests::test_an_output_that_is_a_symbolic_link_loop_is_refused_naming_it`,
  `skills/ejryan89-code-review-core/scripts/test_review_runtime.py::CommittedReadTests::test_a_failed_cat_file_is_named_with_the_reason_git_gave_and_a_wrong_answer_apart_from_it`,
  `skills/ejryan89-code-review-core/scripts/test_review_runtime.py::BatchFailureTests::test_a_batch_that_answers_and_then_fails_is_named_by_its_stderr_on_one_line_or_its_exit_code`,
  `skills/dotnet-format/scripts/test_msbuild_packages.py::PackageTests::test_a_failed_evaluation_is_named_by_msbuild_s_error_lines_on_one_bounded_line_or_its_exit_code`,
  `tests/tools/test_mutation_gate.py::CoverageReachFixtures::test_a_suite_failed_unmutated_is_named_by_the_end_of_pytest_s_output_or_its_exit_code`,
  `tests/tools/test_mutation_gate.py::SummaryFixtures::test_a_reach_the_cap_left_unmeasured_leaves_the_run_unfinished_while_a_mutant_it_ran_is_open`,
  `skills/audit-skill/scripts/test_skill_inventory.py::SubagentSettingTests::test_a_doc_that_is_not_utf8_text_fails_tools_whether_the_skill_or_a_dependency_holds_it`,
  `tests/tools/test_worktrees.py::NewWorktreeTests::test_a_check_ignore_that_fails_is_named_by_git_s_reason_never_as_an_unignored_folder`,
  `skills/repo-cleanup/scripts/test_pr_status.py::BranchTipListingTests::test_a_listing_that_failed_or_holds_no_nul_is_named_by_git_s_reason_on_one_line_or_its_exit_code`,
  `skills/repo-cleanup/scripts/test_pr_status.py::PatchMatchTests::test_a_diff_that_fails_is_named_by_git_s_reason_on_one_line_or_its_exit_code`,
  `skills/audit-ai-config/scripts/test_audit_ai_config.py::UnexaminedPathTests::test_an_unreadable_artifact_is_named_by_its_error_on_one_line_or_by_its_kind_when_the_error_says_nothing`,
  `skills/ejryan89-skill-core/scripts/test_powershell_commands.py::test_a_pwsh_that_lists_no_commands_is_named_by_its_errors_on_one_line_or_its_exit_code`,
  `tests/deployer/test_check.py::CheckCommandTests::test_a_floored_tool_whose_version_cannot_be_read_is_unusable_never_found`,
  `skills/dotnet-dependencies/scripts/test_sdk_why.py::test_a_run_that_fails_after_part_of_an_answer_is_named_by_what_it_printed_after_it_on_one_line`,
  `tests/deployer/test_deploy_at.py::DeployAtTests::test_an_export_git_fails_is_named_by_git_s_reason_on_one_line_or_by_its_exit_code`,
  `tests/deployer/test_render_contexts.py::RenderedRefusalStepTests::test_a_powershell_parse_that_fails_printing_nothing_is_powershell_s_failure_not_the_source_s`,
  `tests/deployer/test_render_contexts.py::RenderedRefusalStepTests::test_a_bash_syntax_check_that_fails_printing_nothing_is_bash_s_failure_not_the_source_s`,
  `tests/deployer/test_check.py::CodexSandboxProbeTests::test_a_failed_or_silent_probe_names_no_mode_and_says_why_on_one_line_or_by_its_exit_code`,
  `skills/ejryan89-skill-core/scripts/test_pdf_tool.py::PdfPolicyTests::test_a_probe_that_fails_is_named_by_its_status_before_its_output_is_decoded_or_read_as_a_banner`,
  `skills/ejryan89-skill-core/scripts/test_git_client.py::SubprocessRunnerTests::test_a_temporary_file_the_runner_cannot_make_is_an_execution_error_never_a_missing_git`,
  `skills/ejryan89-skill-core/scripts/test_github_client.py::DecodingTests::test_a_temporary_file_or_folder_the_runner_cannot_use_is_an_execution_error_never_a_missing_cli`,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_every_failure_names_the_reason_it_gave`, which
  refuses a formatted string that names a command's exit status without its output or the reason line of it, but as
  the fallback for a command that printed nothing, and a handler of an OSError that answers with a message of its own
  dropping the error's text, unless the module states why in REASON_ALLOWED,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_every_exit_code_a_message_gives_is_stated_with_its_status`,
  which refuses a formatted string that gives an exit code as the number alone, unless the module states in
  EXIT_FIELD_ALLOWED why the code is a field of a line
- **Search for:** `rg -nU "except (OSError|ValueError|UnicodeDecodeError)[^\n]*:\n\s+(print\([^\n]*\)\n\s+)?return 1\b"`,
  a handler that ends every failure in one code; two probes under one `except` that print one message; an `except`
  around a `git` or `gh` call that drops the exception's text; `FAILED KeyError`, `FAILED TypeError`, or
  `FAILED AttributeError` expected by a test; a state decided from the lines a step printed, such as
  `split("\t")[0] ==`, instead of a value the step returned; a recorded failure a later, different command clears;
  a reader that returns None or `{}` for every fault, whose caller then refuses a field of it as missing; an entry
  point's message about where it runs, such as "Run this inside the repository", printed after any git failure;
  a wait for a response that passes over every line `json_reader` refuses, reporting a refused answer as a timeout;
  a `write_text(` or `.open("a"` of a results or summary file after an entry point printed its verdict lines, outside
  any handler, so its failure ends in `run_main`'s generic line after them rather than one its docstring names;
  `rg -n "kind (in|==) .*\"git\"|except GitError" -g '*.py'` beside a fetch or `ls-remote` whose failure is reported
  as the remote's, where `GitError.origin_failed` is meant; a classifier that tells a local path by the name of the
  folder it lies in, such as `.git/`, where the caller can ask git for its git directory;
  `rg -nU "returncode != 0[^\n]*:\n\s+(raise \w+\(|return )f?\"[^\"\n]*\"" -g '*.py'`, a failed command raised or
  returned by its name or exit code alone, dropping the stderr or output that says why; an `except` that returns or
  raises fixed text in place of the exception's;
  `rg -n "(exits|exited|exit code|status)[^\"]*\{\w*(code|status)\}" -g '*.py'`, a message that gives an exit code its
  function was handed or a helper returned, which the policy does not read, so `-15` or `3221225477` reads as a code the program chose;
  a measurement printed for a file beside the line that says it could
  not be measured, or a file a reader skips where its docstring says the command fails on one;
  an `except FileNotFoundError` around a program's start, `run_bounded`, `streaming`, or `Popen`, read as the program
  missing, where a temporary file the runner cannot make or a working folder that does not exist raises it too, and
  only `executable_locator:located_command` decides that a program is missing; a test's comment that concedes the output
  it pins names the wrong thing, such as `even when only the base moved` above a message that names the head.
- **Examples:** #1511, #1840, #1855, #1910, #2022, #2181, #2207, #2209, #2477, #2548, #2596, #2697, #2738, #2763,
  #2766, #2794, #2805, #2824, #2754, #3186, #3373, #3379, #4205

### A refusal ends with the step to take

- **Rule:** A deployer refusal names what is wrong on its `ERROR:` line and the step to take on a line of its own,
  or its module states beside the code why it needs none: every caller adds the step, or it is caught before it
  reaches the user. The step is one its reader can take from where the refusal reaches them.
- **Why:** A refusal that names only what is wrong leaves its reader to guess the fix, a step inside the
  `ERROR:` line reads as part of the failure, and a step the refusal's own context rules out sends its reader to a fix
  that changes nothing. A command a refusal prints is run as printed, so it works in the state refused, and it holds a
  setting's name only when Bash and PowerShell both read every character of the name as written: no one quoting serves
  both shells, so any other name is given in words, flattened, with no command.
- **Use:** `deployer.errors:see_recovery`, `deployer.errors:DEBUG_HINT`, `deployer.source:COMPLETE_CHECKOUT`,
  `deployer.source:SOURCE_JSON_REMEDY`, `deployer.errors:SourceRefusal`, `deployer.source_ref:exported_refusals`,
  `file_lock:refusal_step`, `remote_url:setting_step`, `remote_url:several_urls`
- **Guard:** `tests/validation/refusal_steps.py::RefusalStepPolicies::test_every_deployer_refusal_ends_with_a_step`,
  `tests/validation/refusal_steps.py::RefusalStepPolicies::test_no_deployer_suite_checks_a_refusal_and_its_step_apart`,
  `tests/deployer/test_remedies.py::RefusalStepTests`,
  `tests/deployer/test_deploy_at.py::DeployAtTests::test_a_ref_whose_source_json_does_not_read_is_refused_with_a_step_naming_its_commit`,
  `tests/deployer/test_deploy_at.py::DeployAtTests::test_a_ref_whose_skill_metadata_the_deployer_refuses_is_refused_with_a_step_naming_its_commit`,
  `tests/deployer/test_deploy_at.py::DeployAtTests::test_a_ref_whose_rendered_skill_the_deployer_refuses_is_refused_with_a_step_naming_its_commit`,
  `tests/deployer/test_deploy_at.py::DeployAtTests::test_a_bash_check_that_fails_printing_nothing_is_refused_with_the_step_for_bash_not_for_the_commit`,
  `tests/deployer/test_deploy_at.py::SourceRefusalTests::test_every_refusal_of_the_source_s_content_is_a_source_refusal`,
  `tests/deployer/test_rendering_locking.py::LockTests::test_a_lock_refusal_that_may_come_beside_a_holder_removes_no_file`
- **Search for:** a `DeployError(` with one positional argument under `deployer/`, or unpacked lines the guard follows
  to one, which it reads; unpacked lines it cannot follow, such as a parameter, a call's result, or a list grown by
  append, with no step written beside them, which it refuses too; a function that takes the step its refusal ends with
  as optional, as `*remedy` does, rather than as a parameter of its own; a `STEP_ALLOWED` entry whose caller no longer
  adds the step; a step written after a semicolon or a full stop inside an
  `ERROR:` line; a new caller of a function its module's `STEP_ALLOWED` names, which must add the step too; a step
  the refusal's own context rules out: an option such as `--dry-run` named as allowed in a refusal a run with that
  option also reaches, the checkout's own file named for a tree `--at` exported (a refusal of the source's content
  raised as a plain `DeployError` rather than a `SourceRefusal`, or a `SourceRefusal` reached outside
  `exported_refusals`), and a lasting fix such as moving the home for an
  `OSError` or `FileLockError` that may pass on a retry; and a test under `tests/deployer/` that checks a refusal's
  `ERROR:` line and its step with `assert_lines`, which finds each line anywhere, rather than `assert_refusal`, which
  holds the step right after its `ERROR:` line, or a `LINES_APART_ALLOWED` entry whose test no longer needs it; and
  an `ERROR:` line the deployer prints itself whose text the guard does not read: built where it is not printed, such
  as a parameter, a call's result other than a deployer function's return, or a name bound more than once, or written
  through a logger or any stream but a print or a write to `sys.stderr` or `sys.stdout`; and a printed `ERROR:` line
  followed by a line that is not its step, such as a progress line, which the guard reads as one.
- **Examples:** #2545, #2563, #2696, #2700, #2933, #3016, #3032

### A report of a change names the change the write made

- **Rule:** A line or result that reports a change states what the write left in place, read from the write
  itself, never the value a step computed before a write that may keep something else.
- **Why:** A write that only moves forward, or keeps a concurrent run's value, otherwise reports a move it did
  not make, and its reader acts on a state that is not there.
- **Use:** `review_batches:WatermarkChange`, which `review_batches:advance_watermarks` sets inside the state
  update, under its lock, as moved, held at what the state already holds, or failed.
- **Guard:** `skills/ejryan89-code-review-core/scripts/test_review_pipeline.py::BatchTests::test_advance_preserves_a_concurrent_later_watermark_and_advances_other_repositories`,
  `skills/ejryan89-code-review-core/scripts/test_review_pipeline.py::BatchTests::test_advance_preserves_an_equal_watermark_date_and_its_timestamp`,
  `skills/ejryan89-code-review-core/scripts/test_review_pipeline.py::BatchTests::test_a_watermark_line_moves_from_the_date_the_state_held_not_the_batch_s`
- **Search for:** a callback passed to `update_state(` or another locked read-modify-write whose caller prints or
  returns the value it handed the callback; `if existing is None or new >` or `setdefault(` in such a callback
  with no result recorded beside the write; a status line formatted from a candidate, a plan, or a request rather
  than from what the write returned; `!=` between a recorded commit, path, or version and a lookup that answers None
  for one that is gone, whose branch says it moved or stays.
- **Examples:** #2595

### A caller catches the whole error family its callee raises on content

- **Rule:** A caller handles every error its callee raises for bad content, by the family the callee exports or a
  superclass of it, never by one member.
- **Why:** The member left out escapes as an unhandled error where the caller promised a refusal.
- **Use:** each shared reader's family, `json_reader:CONTENT_ERRORS`, `json_writer:CONTENT_ERRORS`,
  `xml_reader:CONTENT_ERRORS`, `frontmatter:CONTENT_ERRORS`, `typed_text:CONTENT_ERRORS`,
  `guidance_record:CONTENT_ERRORS`, `check_provenance:CONTENT_ERRORS`, and `diff_paths:CONTENT_ERRORS`, named whole in
  the handler, and the readers each module names, such as `json_reader:CONTENT_READERS`; `review_json:CONTENT_ERRORS`
  and `file_presence:NotAFile`; `review_io:PersistenceError`, the family of `review_io:read_json`, which the
  content-errors policy's `tests.validation.python_checks:core_reader_families` names for that reader;
  `deployer.journal:RECOVERY_FAILURES`, every failure a recovery step meets that a rerun would meet again; and
  `link_probe:link_text`, which reads a link's text and raises `link_probe:UnreadableLink`, an OSError, where
  Windows' os.readlink raises ValueError for a reparse point it cannot read.
- **Guard:** `tests/validation/python_checks.py::PythonChecksPolicies::test_each_handler_around_a_reader_catches_its_whole_content_family`,
  `tests/validation/test_repository_hygiene.py::PrivateReferenceLinkTests::test_a_link_whose_target_windows_cannot_read_is_named_rather_than_raising`,
  `tests/malformed_input/test_malformed_input.py::test_each_reader_refuses_or_documents_accepting_each_case`,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_json_reader_is_the_one_parse_of_json`,
  `tests/validation/test_python_checks.py::test_content_errors_policy_reads_read_json_as_raising_persistence_error`,
  `tests/validation/test_python_checks.py::test_content_errors_policy_reads_the_family_named_for_a_core_reader`,
  `tests/deployer/test_recovery_migration.py::RecoveryFailureTests::test_each_failure_other_than_an_os_error_a_rerun_repeats_sends_a_committed_run_to_the_manual_steps`,
  `tests/deployer/test_recovery_migration.py::RecoveryFailureTests::test_each_failure_recovery_expects_outside_a_step_fails_its_run_and_the_next_still_recovers`,
  `skills/ejryan89-code-review-core/scripts/test_review_pipeline.py::BatchTests::test_a_review_report_that_is_not_utf8_fails_only_its_repository`,
  `tests/tools/test_runtime_changelogs.py::test_a_fetch_of_an_address_urllib_cannot_read_fails_as_unreadable_never_raises`
- **Search for:** `except json.JSONDecodeError`, `except UnicodeDecodeError:`, or `except tomllib.TOMLDecodeError:`
  around a reader that raises more; `except ValueError` near an `xml_reader`, `tomllib`, or `csv.` call; an `except X`
  around a helper that raises a class outside `X`; an `except (`, `OSError`, or `ValueError` around a
  `validate_record_pair` or `read_json` call with no `PersistenceError` beside it; `read_text(encoding="utf-8")`
  with no `errors=` inside a validator whose callers catch only its own error class, where a file that is not
  UTF-8 escapes as `UnicodeDecodeError`; `.encode("utf-8")` of a name read
  from disk with no handler, which raises `UnicodeEncodeError` for a lone surrogate or a surrogate escape; in the
  content-errors policy, a table merged into `self.families[` that a second reader fills too, replacing a family
  without a problem, or an entry stored with no class; a `urlopen(` or `http.client` call whose handler names
  `OSError` or `ValueError` but not `http.client.HTTPException`, which `InvalidURL` and `IncompleteRead` are, or
  whose `Request(` or port read sits outside the `try`.
- **Examples:** #1634, #1816, #1874, #2221, #2294, #2351, #2358, #2591, #2701

### A result cut short says it was cut

- **Rule:** A result a limit, budget, cap, or page size cut short says so, by a flag, a line, or a field its reader
  checks.
- **Why:** A listing cut at its limit otherwise reads as the whole set, and what lies past the cut is never judged.
- **Use:** `github_client:GitHubClient.capped_list`, which asks gh for one more item than its limit and says whether
  GitHub held more; `bounded_process:run_bounded`, `pr_status:_list_pulls`, `audit_repository:duplicates`,
  `review_guidance:overlaps`, `tools.mutation_gate:unfinished_line`, `deployer.plan:reported_diff`, and
  `review_github:PullFiles.cut`, which says whether a pull request's file listing holds the files it changes. For git's
  history, `git_worktrees:is_shallow`, which says whether a clone's is cut.
- **Guard:** `tests/validation/python_checks.py::PythonChecksPolicies::test_no_gh_listing_is_capped_outside_the_client`,
  which refuses a limit passed to gh by hand outside the GitHub client unless its module states why,
  `skills/ejryan89-skill-core/scripts/test_github_client.py::CappedListTests`,
  `.claude/skills/audit-repository/scripts/test_audit_repository.py::DuplicateTests::test_a_search_that_finds_exactly_what_it_lists_is_not_cut`,
  `skills/review-insights/scripts/test_review_guidance.py::ReportTests::test_a_search_that_stops_at_its_budget_is_named_in_a_fact_line_and_the_input`,
  `tests/tools/test_mutation_gate.py::SummaryFixtures::test_a_run_the_cap_cut_short_says_so_on_its_first_line_naming_each_module_and_its_counts`,
  `skills/review-document/scripts/test_review_document.py::PullRequestTests::test_a_file_listing_shorter_than_the_files_the_pull_request_changes_fails_before_any_document_is_read`,
  `skills/ejryan89-code-review-core/scripts/test_adversarial_inputs.py::ChangeSizeTests::test_a_file_listing_cut_short_or_read_at_a_moved_head_is_refused_by_each_of_its_readers`,
  `tests/deployer/test_plan.py::UnmanagedDiffTests`,
  `skills/ejryan89-code-review-core/scripts/test_review_binaries.py::test_a_shallow_checkout_that_lacks_the_deletion_answers_unknown_and_never_no`
- **Search for:** `"--limit"` in a `gh` call whose result is never compared with the limit; a pull request's
  `pulls/<n>/files` pages read outside `review_github:GitHubClient.list_pull_files`, or its `PullFiles` used without
  comparing `files` with `changed`, since GitHub's files API lists at most 3,000; a slice such as
  `[:MAX_RELATED_TESTS]` or `rg -n "\[:[A-Z_a-z]*(LIMIT|MAX|BUDGET|CAP)[A-Z_a-z]*\]"` with no flag beside it; a
  `break` on a counter in a loop that returns no sign it stopped; `"log"`, `"rev-list"`, or `"merge-base"` in a git
  call under `skills` or `deployer`, which reads a user's checkout, with no `--is-shallow-repository` asked, since a
  shallow clone's history is cut and git does not say so.
- **Examples:** #1845, #1857, #1864, #1891, #2213, #2220, #2482

### One source that cannot be read costs only its own findings

- **Rule:** A run over several independent sources, such as changelogs, pages, or repositories, lists a source it
  cannot read as a line of its own and still reads the others, and a request to a remote API asks for a page its
  server answers within its time.
- **Why:** One source's failure that stops the run hides every other source's findings, and a page too large for the
  server's time fails every run until someone reads the failure.
- **Use:** `tools.runtime_changelogs:watch`, which lists a changelog it cannot read and reads on, and
  `tools.runtime_changelogs:RELEASES_PER_PAGE`.
- **Guard:** `tests/tools/test_runtime_changelogs.py::MainTests::test_a_changelog_that_cannot_be_read_is_listed_and_the_others_and_the_pages_keep_their_watch`,
  `tests/tools/test_runtime_changelogs.py::MainTests::test_github_releases_are_asked_for_thirty_a_page_which_the_api_answers_in_its_time`
- **Search for:** a comprehension that calls a reader raising on one source across all of them, as
  `rg -n "\[\(\w+, \w+\([^)]*\)\) for \w+ in "`, with no `except` per source; `per_page=100` on an endpoint whose
  items carry long bodies, such as releases.
- **Examples:** #2286

### A number read from text is bounded

- **Rule:** A whole number read from text, an argument, a file, or another program's output is read with its bounds
  and its digit count limited, and a value outside them is the reader's documented refusal.
- **Why:** An unbounded `int()` turns a hostile or garbled value into a `ValueError` past the digit limit, a huge
  allocation, or a negative count the code never expected.
- **Use:** `whole_number:read`, which raises the caller's named error, and `whole_number:parse`, which gives None, for a
  number in any other text, both capped at `whole_number:DIGIT_LIMIT`; `whole_number:argument`, the argparse type
  of every option that takes one; `json_reader:loads` for a JSON number, which refuses one past the same cap, and
  `typed_fields:FieldReader.integer` for its bounds; `process_identity:read_pid` for a PID, bounded by the
  platform's range so none is truncated to another process's; `versions:find` and `versions:read` for a version, each
  number read through `whole_number:parse`; and `json_writer:dumps`, which refuses an integer past the same cap by name.
- **Guard:** `tests/validation/python_checks.py::PythonChecksPolicies::test_whole_number_is_the_one_reader_of_a_number_from_text`,
  `tests/validation/test_python_checks.py::test_int_parse_policy_refuses_a_group_or_a_digit_tested_value_outside_whole_number`,
  `tests/validation/test_python_checks.py::test_int_parse_policy_refuses_an_option_read_with_int_or_float`,
  `tests/validation/test_python_checks.py::test_each_policy_refuses_every_form_its_documentation_names`,
  `skills/ejryan89-skill-core/scripts/test_whole_number.py::ReadTests`,
  `skills/ejryan89-skill-core/scripts/test_whole_number.py::ArgumentTests`,
  `skills/ejryan89-skill-core/scripts/test_json_reader.py::RefusalTests::test_an_integer_past_the_shared_digit_cap_is_refused_whatever_its_sign`,
  `skills/ejryan89-skill-core/scripts/test_typed_fields.py::FieldReaderTests::test_an_integer_within_its_bounds`,
  `skills/ejryan89-skill-core/scripts/test_process_identity.py::PidRangeTests::test_a_pid_is_read_within_the_platforms_range_and_anything_else_is_refused_by_its_path`
- **Search for:** `rg -n "int\(\w+\.group\(|int\(match\["`, a number taken from a regular expression whose pattern
  has `\d+` or `[0-9]+` rather than a bounded count; `.isdigit()` before an `int(`, which admits digits `int` reads
  past any bound; `int(` on a `.split(` of another program's output; `float(` on text from a file or an argument with no
  `math.isfinite`; `int(` on each item of a `.findall(`, or on text a `re.fullmatch(r"[0-9]+", ...)` admitted, which
  bounds no length; a refusal worded "more than N digits" for a `\d` group,
  which also admits digits that are not ASCII; `type=int` or `type=float` in an `add_argument`, and an argparse type
  function that returns `int(value)`, which read `1_0` as 10 and an Arabic-Indic three as 3; an integer read from a
  file and handed to a `ctypes` call, whose declared type holds the kind and truncates the range.
- **Examples:** #1611, #1729, #1879, #1886, #1895, #1897, #2189, #2215, #2217

### One fact has one owner

- **Rule:** A fact the repository states, a vocabulary, a set the code owns, a status line, a prompt list, or a
  normalizer, lives in one place, and every other place reads it from there or is compared with it.
- **Why:** A copy begins identical and then drifts, so a document, a test, or a second module keeps the old fact while
  the owner moves on.
- **Use:** `tests.validation.duplication:_shared_facts`, the registry of facts each read from its owner; where a fact
  is a behavior, the owner's function, such as `frontmatter:Frontmatter.user_only`, `frontmatter:user_only_value` for
  another reader's values, `frontmatter:allowed_entries`, the one reader of a grant list, as a list or a scalar,
  `agent_skills:NAME_PATTERN`, the one Agent Skills name grammar the deployer, audit-ai-config,
  and the evaluation runner read, `typed_text:read_typed`, the read of a title or body file without its byte-order mark, and
  `deployer.journal:finish_backup`, the one rule a committed run's finalization and its recovery settle a backup by,
  and `review_config:REPOSITORY`, the one rule of a repository identity the mute and pull-key patterns are built
  on, and the adapter schema's repository pattern is probed against, and `markdown_sections:find_fences`, the one
  reader of a Markdown fence, `calendar_date:utc_moment` and `calendar_date:parse`, the one readers of a written time
  and date, and `tools.stale_lines:report`, the one stale-file line of the tools that regenerate a
  file.
  A module more than one part of the repository needs moves to skill-core.
- **Guard:** `tests/deployer/test_backup_settlement.py::SettlementTests`, which runs each backup through both paths,
  `tests/deployer/test_frontmatter.py::GrantTests::test_allowed_tools_gives_the_same_grants_in_every_form_claude_code_reads`,
  `skills/ejryan89-code-review-core/scripts/test_review_config.py::ConfigurationTests::test_a_repository_identity_holds_githubs_name_rule_and_every_reader_built_on_it_agrees`,
  `tests/validation/duplication.py::DuplicationPolicies::test_repository_owners_hold_every_shared_fact`,
  `tests/validation/duplication.py::DuplicationPolicies::test_repository_copies_only_what_it_sanctions`,
  `tests/validation/test_duplication.py::SharedFactPolicy`,
  `tests/validation/test_duplication.py::SharedFactPolicy::test_a_re_derived_name_grammar_fails_however_it_treats_consecutive_hyphens_and_an_import_passes`,
  `tests/validation/test_duplication.py::SharedFactPolicy::test_a_name_grammar_built_from_pieces_fails_on_the_line_that_builds_or_compiles_it`,
  which compiles the static text of each re function's pattern, whatever range it spells, and of each string
  literal, concatenation, percent interpolation, f-string, format call, or join that names the range a-z,
  following a name its scope binds once; a piece imported from another module, a name bound twice, a piece a
  function returns, an unpacking, and a range spelled another way that no re call in its module is given are
  stated limits,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_json_reader_is_the_one_parse_of_json`,
  `tests/validation/one_helper.py::OneHelperPolicies::test_a_written_date_or_time_is_read_only_through_its_one_helper`,
  `tests/validation/skill_grants.py::SkillGrantsPolicies::test_skill_markdown_names_every_status_line_its_scripts_print`,
  `tests/validation/workflows.py::WorkflowsPolicies::test_deployable_workflow_answers_every_prompt_configure_declares_in_every_job`,
  `tests/code-review/test_format_contract.py::test_the_threat_model_rows_name_each_file_the_analyzer_inventory_parses`,
  `.claude/skills/review-repository/scripts/test_review_repository.py::test_the_trust_boundary_route_matches_its_scripts_and_each_pattern_matches_a_file`,
  `tests/validation/test_duplication.py::SharedFactPolicy::test_a_fence_read_by_hand_fails_and_one_read_through_find_fences_passes`,
  which refuses a fence read by hand outside the one fence reader: its run, as a literal or a name bound to one,
  tested at a line's start or end, given to a str method that finds, counts, splits at, or takes it off, as split,
  find, partition, or count, compared with a line by in or ==, or given as the pattern of an re function, however re
  is imported, or its marker given to a strip whose result is compared with the line or measured against it; a run
  given by keyword, to a str method called unbound, or as a case pattern, and a strip bound to a name before it is
  measured or compared, one whose length is compared, or one compared with an empty string or tested by not, are
  stated limits
- **Search for:** a module-level `frozenset({` or tuple of strings whose members another module also spells; a
  document's list of names, flags, or modules that a module's constant holds; a `print(` of a status line no
  `SKILL.md` names; a second `json.loads(`, `os.lstat(`, or other helper beside the one skill-core owns;
  `rg -n "def (_?inside|strictly_inside|_lexically_inside)\b"` and other helpers of one job held in several modules;
  a fence's run built at runtime, as from its marker by `*`, or held in an attribute or another module's name,
  which the fence guard cannot read;
  a name grammar's piece imported from another module, bound twice, or returned by a function before it is joined,
  which the name-grammar guard cannot read;
  a live step and its recovery, such as a run's finalization and the completion of an interrupted one, each deciding
  in its own code what becomes of the same state on disk; a repository walk through `file_presence.matching` or
  `os.walk` with a skip set of its own, rather than `folder_walk.walk_files`.
- **Examples:** #1349, #1477, #1495, #1596, #1679, #2219, #2295, #2296, #2701, #2718, #2734, #2738, #2748, #2775, #2832,
  #3242, #3244

### A promise in prose is held where its reader reads it

- **Rule:** A promise a document, a `SKILL.md`, or a docstring makes is held by a test that reads it from there, and a
  universal claim names its exceptions.
- **Why:** A test that restates a document's wording pins the drift instead of the promise, and a claim of "never" or
  "every" with an unstated exception misleads the reader who relies on it.
- **Use:** `tests.validation.skill_layout:runtime_page_problems`, `tests.validation.workflows:token_reach_problems`
- **Guard:** `tests/validation/markdown_links.py::MarkdownLinksPolicies::test_every_test_a_document_cites_exists`,
  `tests/validation/test_skill_layout.py::SkillLayoutFixtures::test_runtime_page_policy_holds_each_support_statement_to_the_metadata`,
  `tests/validation/workflows.py::WorkflowsPolicies::test_a_token_step_that_runs_the_pull_requests_own_code_is_described_as_doing_so`,
  `tests/deployer/test_backup_settlement.py::RecoveryStopsTests::test_when_recovery_fails_names_every_stop_recovery_makes`,
  which reads each stop from the code and fails one the guide's list leaves out,
  `skills/dotnet-format/scripts/test_csharp_layout.py::test_each_status_word_a_scripts_docstring_names_is_one_it_prints`,
  which fails a dotnet-format script's docstring naming a status word the script never prints,
  `tests/validation/workflows.py::WorkflowsPolicies::test_every_deployable_job_deploys_on_a_bash_it_proves_meets_validations_bash_floor`,
  which fails a fresh-runner job that installs less than the installation guide tells a user to
- **Search for:** an `assertEqual(` or `assertIn(` on a literal sentence a document states, where the test could read
  the document or the shared constant; `never`, `always`, `nothing`, `every`, or `only` in a `SKILL.md` or a
  docstring, each checked for a test of its exception; a docstring's exit codes against the function's `return` and
  `sys.exit(` values; a statement of which code a credential or the run's token reaches, checked for the code a
  pull request can change at those paths; a document's list of the cases a step stops or refuses on, checked against
  each `return False` or `raise` of that step.
- **Examples:** #1317, #1584, #1629, #1861, #1864, #1869, #2224, #2237, #2296, #2694, #2696

### A reader refuses a shape it does not know

- **Rule:** A reader of input or of another program's output accepts the shapes it was written and tested for and
  refuses or reports as unknown any other, never passing over it and judging what is left.
- **Why:** A skipped entry, an ignored field, or a top-level value of the wrong type lets the reader judge a partial
  input as whole.
- **Use:** `typed_fields:FieldReader.json_object`, which refuses an unknown key, `xml_reader:read_xml`, which refuses
  a document type or entity declaration, `deployer.discovery:ListingError`, `skill_inventory:hooks_file_hooks`,
  which refuses a hooks file member of another kind at every level, by name, `msbuild_reader:mapping`, which reads an
  absent section as empty and refuses one of another kind, and the shepherd's `shepherd_pull_requests:objects` and
  `shepherd_pull_requests:member`, which refuse a gh listing or field of another kind than the shepherd acts on, and
  `shepherd_pull_requests:reported` and `shepherd_pull_requests:present`, which refuse a member that decides a write
  when the listing leaves it out, so an absent field is never read as the answer that permits the write, and
  `tools.claude_stream:events`, the one reader of Claude Code's stream-json output, which refuses a line that is JSON
  but no event object, or JSON the shared JSON reader refuses, by its line, and `tools.runtime_canary:read_records`,
  which refuses a records line that is JSON but no record object the same way, and `review_dispatch:_log_entries`,
  which refuses a read log line that is JSON but none of the entries the guard writes, by its line, and `review_batches:load_batch`, which reads a batch file whole before the
  advance or prepare command uses any field of it, and `git_client:nul_records`, which refuses a git listing whose
  last field no NUL ends or whose fields make no whole records, so a record cut short is never paired with the next.
- **Guard:** `skills/ejryan89-skill-core/scripts/test_typed_fields.py::FieldReaderTests::test_an_object_holds_its_required_fields_and_no_unknown_one`,
  `tests/malformed_input/test_malformed_input.py::test_each_reader_refuses_or_documents_accepting_each_case`, which
  fails a reader that answers on a field or a list item of another type it does not document taking,
  `tests/malformed_input/test_malformed_input.py::test_a_field_case_changes_one_field_of_the_readers_own_document`,
  `tests/tools/test_claude_stream.py::test_a_json_line_that_is_no_object_is_refused_by_its_line_and_kind`,
  `tests/tools/test_claude_stream.py::test_a_json_line_the_reader_refuses_is_refused_by_its_line_never_passed_over`,
  `tests/tools/test_runtime_canary.py::RecordRefusalTests::test_a_json_line_that_is_no_object_is_refused_by_its_line_and_kind_not_skipped`,
  `.claude/skills/shepherd-pull-requests/scripts/test_shepherd_pull_requests.py::ShapeTest::test_a_pull_request_member_the_listing_leaves_out_or_nulls_is_malformed_never_a_default`,
  which holds a written-out row for every member the shepherd lists, absent and null, and fails when the listing
  gains a member without one, and
  `.claude/skills/shepherd-pull-requests/scripts/test_shepherd_pull_requests.py::ShapeTest::test_a_check_run_member_the_rollup_leaves_out_is_malformed_never_a_default`,
  the same table for each check run in a rollup, and
  `tests/deployer/test_state_files.py::ReaderTests::test_a_journal_entry_with_any_key_of_another_type_is_malformed_never_an_error`,
  which gives every key of each journal entry the deployer writes a list, an object, and a number, and
  `skills/ejryan89-code-review-core/scripts/test_review_pipeline.py::BatchTests::test_advance_refuses_each_batch_field_of_another_kind_naming_it_with_the_state_unchanged`,
  `skills/ejryan89-code-review-core/scripts/test_review_guard.py::ReadLogTests::test_counting_refuses_a_log_line_that_is_json_of_another_shape_by_its_line`, and
  `skills/ejryan89-skill-core/scripts/test_git_client.py::NulListingTests::test_nul_records_refuses_a_record_cut_short_or_a_field_no_nul_ends`,
  `tests/malformed_input/test_malformed_input.py::test_every_function_that_calls_a_shared_reader_is_held_reached_pending_or_named_no_reader`,
  which fails a function calling a shared reader that no table holds, no held reader of its own module reaches, and
  neither the pending list nor NOT_READERS, the functions named as no reader with the reason, names, passes a helper
  a held reader reaches, and fails a pending or NOT_READERS name the scan no longer finds unheld
- **Search for:** `if not isinstance(` followed by `continue` in a loop over another program's entries; `.get(` with a
  default, or `["key"]`, on `json_reader` output with no `isinstance` or `FieldReader` check; a top-level value used
  without `isinstance(value, dict)`; a regular expression over another program's output with no branch for no match;
  `member(` or `.get(` followed by `or "<default>"`, `is not None`, or `is None` where the member decides a write,
  such as arming, holding, or a rerun, and an absent member would read as the answer that allows it;
  `rg -n "\.get\([^)]*\)\)? (not )?in [A-Z_{(]"`, a field read from a file tested against a set, a frozenset, or a
  dictionary before its type is checked, which a list or an object fails with `TypeError` rather than as malformed;
  `zip(` with `strict=False`, or `next(` with a default, over the fields of a git listing split on NUL.
- **Examples:** #1890, #1892, #2054, #2227, #2235, #2292, #2564, #2589, #2701, #2705

### A reader of another program's language reads it as that program does

- **Rule:** A reader of another program's language or output reads it as that program does, held by a differential
  test against the program itself or by output captured from it with its provenance. At a trust boundary, where
  reading every construct as the program does has not converged, the reader fails closed instead: it understands an
  explicit table of constructs, refuses every other one, and holds each table to the catalogue the program lists of
  itself, so a construct it never met is a refusal rather than a pass.
- **Why:** A hand-written reader that misses a construct the program reads lets a command or an entry pass unjudged.
  The hub guard's modelling reader closed one spelling per fix and every review found the next, until it was rebuilt
  to refuse what it does not understand; being a guard against accidents rather than a trust boundary, it was later
  narrowed to read git's own words alone and allow the rest, with a check of the hub's state behind it.
- **Use:** `option_reader:option_refusal`, `bash_syntax:simple_commands`, every
  command Bash may run for a script, read through the one Bash grammar, each on the line it starts, and
  `command_wrappers:bash_program`, the program a Bash command's word names by its file name, `text_lines:text_lines`,
  the lines of a file an author writes, broken only where YAML, CommonMark, and .NET break them, and
  `markdown_sections:code_block_lines`, the fenced and indented code blocks CommonMark reads, and
  `runtime_support:starts_git`, which reads a Python call as git's only when the function it calls starts git, and
  `audit_repository:grep_pattern`, the part of a line git grep built with PCRE takes as fixed text: no backslash-E and
  no more than PCRE compiles, and the one owner of each language, never a pattern of a reader's own, as "One fact has
  one owner" holds a fact: `bash_syntax:refusing`, which turns the grammar's refusal into the caller's named one,
  `bash_syntax:expansion_start`, where a word's first glob or brace expansion starts, read in the word whole,
  `bash_syntax:uncommented_text`, a Bash text without its comments, `markdown_sections:document_headings` and
  `markdown_sections:top_level_sections`, a document's own headings and sections, `markdown_sections:prose_code_spans`,
  a document's code spans outside its code blocks, by whole backtick runs, `markdown_sections:session_commands`, a
  console session's commands, and `prose_paths:PROSE_PATH`, a path written bare in prose
- **Guard:** `tests/tools/test_bash_syntax.py::ArrayAssignmentTests::test_an_array_assignment_to_a_subscript_is_read_where_bash_reads_an_array`,
  `skills/ejryan89-skill-core/scripts/test_git_subcommands.py::test_a_git_command_is_read_wherever_bash_starts_a_command`,
  `skills/ejryan89-skill-core/scripts/test_git_subcommands.py::test_git_or_a_shell_named_by_a_path_or_with_exe_is_read_as_bash_runs_it`,
  `skills/ejryan89-skill-core/scripts/test_git_subcommands.py::test_a_dashed_git_program_is_read_as_its_git_subcommand`,
  `skills/ejryan89-skill-core/scripts/test_git_subcommands.py::test_a_command_whose_own_program_only_running_names_may_run_any_git_subcommand`,
  `skills/ejryan89-skill-core/scripts/test_git_subcommands.py::test_a_here_document_s_body_is_read_as_data`,
  `skills/ejryan89-skill-core/scripts/test_git_subcommands.py::test_a_bash_line_ends_at_lf_alone`,
  `skills/ejryan89-skill-core/scripts/test_git_subcommands.py::test_a_script_the_grammar_refuses_raises_its_error`,
  `tests/tools/test_bash_syntax.py::test_simple_commands_read_every_command_bash_may_run_from_its_program`,
  `tests/tools/test_bash_syntax.py::test_a_function_is_named_only_by_a_word_bash_defines_it_by`,
  `tests/validation/test_shell_readers.py::test_shell_command_extraction_reads_bash_as_the_grammar_reads_it`, which
  holds validation's shell command reader to the grammar's reading of a here-document's body, a comment, arithmetic,
  and a function's arguments,
  `tests/validation/test_shell_targets.py::ShellTargetsFixtures::test_a_bash_token_is_quoted_where_bash_keeps_its_rendered_value_whole`,
  which renders each template form with a spaced value and runs it in Bash, so a token is quoted only where Bash keeps
  the value whole,
  `tests/validation/test_shell_targets.py::ShellPresenceFixtures::test_a_presence_test_however_its_program_is_reached_is_refused`,
  which reads a presence test's program past each wrapper, path, and assignment Bash runs it through,
  `tests/validation/test_suite_discovery.py::test_each_bash_form_the_policy_refuses_fails_under_pipefail_in_bash`,
  which runs each form the pipe-race policy refuses in Bash under pipefail, where each exits 141,
  `tests/tools/test_bash_syntax.py::test_each_command_keeps_the_line_its_first_word_stands_on_as_bash_traces_it`,
  which holds the grammar's line for each command to the line Bash's own trace gives it,
  `tests/tools/test_captured_samples.py::test_every_sample_is_named_by_a_suite_that_reads_it`, which fails a captured
  sample no suite names, so real output no reader is held to is found,
  `tests/validation/test_skill_scripts.py::SkillScriptsFixtures::test_shell_command_extraction_runs_a_program_a_quoted_function_name_never_defined`,
  `skills/ejryan89-skill-core/scripts/test_git_client.py::IsolatedClientTests::test_a_plain_client_refuses_a_command_line_setting_that_can_define_an_alias`,
  `skills/ejryan89-skill-core/scripts/test_git_client.py::IsolatedClientTests::test_a_plain_client_refuses_every_carrier_of_another_command_in_every_spelling`,
  `tests/tools/test_captured_samples.py::test_every_sample_has_its_provenance_and_every_provenance_its_sample`,
  `tests/tools/test_runtime_changelogs.py::test_a_term_matches_only_where_a_real_entry_names_it`,
  `.claude/skills/shepherd-pull-requests/scripts/test_shepherd_pull_requests.py::ShapeTest::test_the_recorded_rollup_reads_its_newest_validation_run`,
  which reads a check rollup recorded from gh's pull request listing, and
  `.claude/skills/shepherd-pull-requests/scripts/test_shepherd_pull_requests.py::ShapeTest::test_a_check_no_workflow_reports_neither_satisfies_nor_blocks_the_required_check`,
  `skills/dotnet-dependencies/scripts/test_msbuild_conditions.py::test_a_number_is_read_as_msbuild_reads_one_and_any_other_spelling_leaves_the_comparison_unsettled`
  and
  `skills/dotnet-dependencies/scripts/test_msbuild_conditions.py::test_equality_compares_numbers_booleans_and_text_as_msbuild_does`,
  which hold the condition reader to MSBuild's verdicts captured from the .NET SDK's MSBuild, and
  `skills/ejryan89-skill-core/scripts/test_github_client.py::test_a_shorthand_cluster_is_read_as_gh_reads_it`, which
  holds the client's reading of a gh api command to gh's flag parser, a letter it does not read counting as a change,
  and
  `.claude/skills/audit-repository/scripts/test_audit_repository.py::TwinTests::test_a_construct_line_holding_backslash_e_is_searched_as_fixed_text`,
  which holds the twin sweep's fixed-text search to what git grep built with PCRE does with a backslash-E,
  `skills/ejryan89-skill-core/scripts/test_text_lines.py::test_every_other_character_splitlines_breaks_at_is_kept_in_its_line`,
  `tests/validation/test_python_checks.py::test_line_split_policy_refuses_each_split_its_comment_names_and_passes_the_rest`
  and `tests/validation/python_checks.py::PythonChecksPolicies::test_text_is_split_into_lines_where_its_program_ends_one`,
  which refuse a splitlines() of anything but plain bytes, and a split at LF alone of a file an author writes, outside
  a stated reason,
  `tests/validation/test_python_checks.py::test_frontmatter_text_policy_refuses_each_universal_read_and_passes_the_rest`
  and `tests/validation/python_checks.py::PythonChecksPolicies::test_frontmatter_is_read_from_text_as_written`, which
  refuse handing the frontmatter reader a read_text() whose universal newlines make a lone CR, which Codex does not
  break at, a line feed before the reader can refuse it,
  `tests/deployer/test_rendering_locking.py::RenderedExecutableTests::test_an_unexpanded_token_after_lone_cr_line_ends_is_reported_on_its_true_line`,
  which holds the deployer's token refusal to the line an editor shows,
  `tests/deployer/test_frontmatter.py::DocumentTests::test_a_line_breaks_only_where_yaml_breaks_one`,
  `tests/deployer/test_frontmatter.py::DocumentTests::test_the_delimiter_is_three_hyphens_and_yaml_whitespace_alone`, and
  `skills/audit-ai-config/scripts/test_audit_ai_config.py::ClaudeCodeConfigurationTests::test_a_line_that_may_open_a_construct_past_a_blank_line_leaves_every_import_after_it_unknown`, which holds the CLAUDE.md import reader closed on each form marked's readings may part on,
  `skills/ejryan89-skill-core/scripts/test_runtime_support.py::test_only_a_call_that_starts_git_names_a_subcommand`,
  `skills/ejryan89-skill-core/scripts/test_runtime_support.py::test_a_helper_of_the_script_named_for_git_that_starts_none_names_no_subcommand`,
  and `skills/ejryan89-skill-core/scripts/test_forms_considered.py::test_the_section_is_the_one_github_renders`, which
  holds the Forms considered reader to the section GitHub renders for each body,
  `skills/ejryan89-skill-core/scripts/test_powershell_commands.py::test_the_reader_binds_every_spelling_of_every_parameter_as_pwsh_s_binder_does`,
  which binds every spelling of every parameter of each cmdlet the PowerShell reader binds with pwsh's own binder, and
  `skills/ejryan89-skill-core/scripts/test_powershell_startup.py::test_the_reader_runs_the_command_pwsh_s_parser_runs_for_every_spelling_of_every_parameter`,
  which runs pwsh's start-up parser in process over every spelling of every start-up parameter, and
  `tests/validation/language_readers.py::LanguageReaderPolicies::test_no_pattern_spells_a_language_s_structure_outside_its_owner`,
  which refuses a pattern that spells a Bash function header, a comment test, a brace-depth count, an ATX heading, a
  single-backtick code span, a console fence's prompt, or a prose path outside the module that owns its reading,
  unless the module's sanction states why, and
  `tests/validation/folded_ranges.py::FoldedRangePolicies::test_a_range_of_ascii_letters_that_ignores_case_is_read_in_ascii`,
  which refuses a range of ASCII letters that also takes a letter folding to one
- **Search for:** `str.splitlines()` of a file an author writes, which breaks at characters YAML, CommonMark, and .NET
  read as text, rather than `text_lines`; `.replace("\r\n", "\n").split("\n")` or a `split("\n")` of a parameter
  holding such a file, which misses a lone CR, a line end to each of them, and which the policy does not trace to a
  file; a SKILL.md, agent, or other frontmatter file read with `Path.read_text`, or a helper of the module's own that
  normalizes its line ends, before its frontmatter is read, including through a parameter, which the policy does not
  trace, rather than with `frontmatter.document_text`; a `^` or `$` under `re.MULTILINE` over such a file, which anchors at LF alone; a split that rejoins the lines it
  keeps with `"\n"`, which rewrites each CR, rather than `text_lines.lines_and_breaks`; a `---` delimiter judged after `str.strip()` or `str.rstrip()`, which strip
  characters YAML reads as text or forbids; a reader of Markdown that skips fenced code but not indented code; a Python parser or folding, `float(`, `int(` with or without a base, `casefold()`, `lower()`,
  `strip()`, or a pattern with `re.IGNORECASE` and no `re.ASCII`, applied to a value another program reads, each
  checked against that program's own reading of it, as MSBuild reads a number with .NET's invariant `Double.TryParse`
  and compares text with .NET's ordinal comparison ignoring case; a POSIX `shlex` lexer over shell text whose
  words are compared with an operator or keyword, which reads a quoted `';'` or an escaped `\;` as the separator it
  spells, rather than the one Bash grammar, `bash_syntax.parse`, or a function name read from such a word
  rather than from its syntax, which is None for a quoted or escaped name Bash refuses; a glob or a brace expansion
  looked for in each part of a Bash word on its own, which misses one a quoted part splits, as `{"/tmp",}`, rather
  than in the word whole through `bash_syntax.expansion_start`; a wrapper's command read other than through
  `command_wrappers.unwrapped`, so a wrapper `COMMAND_WRAPPERS` names, or one under a build prefix such as `gtimeout`,
  hides the git it runs; a `re.compile(` in `tools/runtime_*.py` or `deployer/discovery.py` with no sample
  under `tests/fixtures/captured-output/`; a test whose sample output was typed rather than captured; a refusal of an
  empty or absent member of another program's entries, such as `reported(..., empty=False)`, whose fixture rows give
  every kind of entry the member typed in, never read from what the program lists for each kind it reports, as gh
  lists a check run no workflow reports with an empty `workflowName`; a refusal of a git command by its subcommand's
  name that a `-c alias.<name>`, `-c include.path`, or `-c includeIf.<condition>.path` on the same command line can
  rename, a `-c help.autocorrect` can turn a misspelled name into, or an `--exec-path=<folder>` can replace; a list
  of the subcommands that take an option, read against `git <command> -h` for every command git lists, that leaves
  one out, as `difftool --no-index` was; a git option table that leaves out one git.c reads a value after, as
  `--shallow-file` was; a failure labelled with `arguments[0]` rather than `git_client.command_name`; a refusal that
  reads the subcommand a client runs but not the command a carrier starts for it, such as `submodule foreach`,
  `rebase --exec` or `-x`, `bisect run`, a transport's `--upload-pack`, or a `-c` setting that names a program, rather
  than an allow-list of the subcommands, actions, and settings that start none; a reader of a gh flag word that takes
  its first two characters for the flag, rather than `gh_shorthands.shorthands`, which reads a cluster such as
  `-ifbody=x` letter by letter as gh does; a fixed pattern handed to `git grep -F` that may hold a backslash-E, which
  git built with PCRE quotes between `\Q` and `\E`, or may run past the compiled size PCRE accepts, about 32 KB of one
  pattern, rather than through `audit_repository.grep_pattern`; a reader of the
  commands a Bash script runs that starts one only at a line's start, an operator, or a substitution, and not after a
  case pattern's `)`, a `;&` or `;;&`, or a function's `()`, or that compares a command's first word, such as
  `head == "git"` or `head in SCRIPT_SHELLS`, with a program's name rather than the file name
  `command_wrappers.bash_program` reads, so `/usr/bin/git` and `git.exe` go unread, or that reads a here-document's
  body as commands or splits the script with `str.splitlines()` rather than at LF alone; a reader of Python calls
  that takes a call's function through a call in its receiver, so `git_output(...).split(...)` reads as
  `git_output`'s call, or by a word of its name alone, so an exception class or a helper named for git that starts
  none counts as a git call, rather than through `runtime_support.starts_git`; a reader of a Markdown body that runs a `<!--` left unclosed inside a paragraph to the
  end of the body, where GitHub shows it as text, that reads one body's fences or list items with a walk of its own
  beside the block walker's, or that removes comments with a pattern of its own, such as `<!--.*?-->`, rather than through `hidden_comments`,
  which reads which code shows them.
- **Examples:** #1412, #1429, #1430, #1592, #1606, #1843, #1851, #1865, #2032, #2088, #2089, #2134, #2135, #2136,
  #2137, #2138, #2139, #2140, #2188, #2225, #2232, #2233, #2234, #2251, #2262, #2274, #2276, #2316, #2411,
  #2418, #2203, #2450, #2476, #2481, #2478, #2555, #2474, #2616, #2776, #2792, #2725, #2753, #2811, #2812, #2820,
  #2511, #2855, #2975, #2976, #2980, #3715

### A recursive parser of input has a depth bound

- **Rule:** A parser that recurses into input it does not control stops at a stated depth and ends in its documented
  refusal, never in a `RecursionError`, and a writer of a value nested from such input judges its depth before it
  writes, never by waiting for the serializer's `RecursionError`.
- **Why:** Nesting past Python's recursion limit escapes the reader as an unhandled error instead of its refusal, and
  the C JSON scanner and the XML parser nest far deeper than a Python walk over what they read can recurse. Where a C
  serializer stops is no contract either: Python 3.15's `json.dumps` writes a list nested 100,000 deep that 3.14's
  stops with a `RecursionError`, so a handler of it refuses on one version and passes the value on another.
- **Use:** `nesting_depth:deeper`, the check a recursive parser makes at each level, raising its own error, against
  `nesting_depth:DEPTH_LIMIT`; `json_reader:loads` and `xml_reader:read_xml`, which refuse a value nested past the
  same limit, so a walk over what they return, such as MSBuild's Choose evaluation, needs no bound of its own;
  `csharp_layout:_brace_level` and `msbuild_conditions:Parser.nested`, a hand-written parser's own check; and
  `python_reader:parse`, `python_reader:parse_expression`, and `python_reader:literal`, the one parse of Python source
  and of a literal, which refuse the parser's overflow, a memory or recursion error, and a tree the parser reads but
  that nests past `nesting_depth:TREE_DEPTH_LIMIT`, as the `python_reader:PythonRefused` their callers handle, so a
  walk over a tree they return, such as `python_names:qualified_name` over an attribute chain, needs no bound of its
  own, though a walk that recurses once per binding a name leads it through still can overflow, as a loop that
  rebinds a name to a long chain of its own value leads it. A tree has its own limit because each link of a flat
  chain, a plus, an elif, or an attribute, nests it one level: a limit that counts a chain's links as a document's
  brackets refuses valid source. Measure a bound against
  input the reader must take, a long chain included, as well as against the walks it protects. A handler around such
  a reader alone names its family and no RecursionError; one that also guards a parser that recurses, such as
  tomllib, keeps it and says which call raises it. `json_writer:nests_too_deep`, the writer's judgment of a value's
  depth against `nesting_depth:DEPTH_LIMIT`, by `nesting_depth:nests_past`'s walk, which `json_writer:dumps` makes before the json module writes and
  `mcp_handshake:group_servers` before it keys a server by its JSON text.
- **Guard:** `skills/ejryan89-skill-core/scripts/test_nesting_depth.py::DeeperTests`,
  `skills/ejryan89-skill-core/scripts/test_json_writer.py::RefusalTests::test_nesting_is_judged_at_the_readers_limit_before_the_json_module_writes`,
  `skills/audit-ai-config/scripts/test_mcp_handshake.py::HandshakeTests::test_a_definition_is_too_deep_one_level_past_the_shared_limit_and_grouped_at_it`,
  `tests/validation/test_python_checks.py::test_content_errors_policy_refuses_a_recursion_handler_around_readers_that_never_raise_it`,
  which also refuses a handler whose only call that recurses is one the standard library runs in C unless its function
  judges the depth with nesting_depth's nests_past,
  `tests/validation/test_python_checks.py::test_content_errors_policy_reads_each_catalogued_call_as_recursing_and_each_plain_method_as_not`,
  `skills/ejryan89-skill-core/scripts/test_json_reader.py::RefusalTests::test_nesting_one_level_past_the_shared_limit_is_refused_though_the_scanner_reads_it`,
  `skills/ejryan89-skill-core/scripts/test_json_reader.py::RefusalTests::test_a_scalar_is_no_level_so_one_at_the_limit_reads_as_an_empty_container_does`,
  `skills/ejryan89-skill-core/scripts/test_xml_reader.py::DepthTests`,
  `skills/ejryan89-skill-core/scripts/test_python_reader.py::ParseTests`,
  `skills/ejryan89-skill-core/scripts/test_python_reader.py::ParseTests::test_a_tree_at_the_limit_parses_and_one_level_past_it_is_refused_as_nested`,
  `skills/ejryan89-skill-core/scripts/test_python_reader.py::ParseTests::test_a_sum_or_elif_chain_at_the_limit_parses_and_one_link_past_it_is_refused`,
  `tests/validation/test_python_checks.py::test_owner_only_policy_refuses_each_reference_outside_its_owners`,
  `skills/dotnet-format/scripts/test_csharp_layout.py::test_braces_nested_past_the_shared_depth_limit_fail_by_name`,
  `skills/dotnet-dependencies/scripts/test_msbuild_conditions.py::ConditionTests::test_negations_and_parentheses_nested_past_the_shared_depth_limit_are_not_settled`,
  `skills/ejryan89-skill-core/scripts/test_json_reader.py::RefusalTests::test_nesting_past_the_recursion_limit_is_refused`,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_json_reader_is_the_one_parse_of_json`,
  `tests/malformed_input/test_malformed_input.py::test_each_reader_refuses_or_documents_accepting_each_case`, whose
  table holds each parser of text by its own grammar's deep nesting, and
  `tests/validation/test_command_reader.py::test_a_run_of_links_of_any_length_names_its_program`, a run of single
  links three times the recursion limit long read to its program
- **Search for:** a function that calls itself on a child of its input with no depth parameter and no
  `except RecursionError`; `literal_eval(` or `ast.parse(` outside `python_reader.py`, whose handler would have to
  name `MemoryError` and `RecursionError` beside `SyntaxError`; `json.loads(` outside `json_reader.py`; an
  `except RecursionError` around `json.dumps(`, `pickle.dumps(`, `repr(`, or another call the standard library runs
  in C, whose depth is judged with `nesting_depth:nests_past` instead.
- **Examples:** #1613, #1617, #1729, #1886, #1893, #2170, #2190, #2390, #2844, #2849, #2851, #3590

### A step taken for each item reads only that item

- **Rule:** A step a reader takes for each item of text somebody else writes reads none of what the items before it left,
  and copies no value whose length that text decides. It keeps the answer it needs as the items pass, and a value each
  item would carry is bounded first, by a refusal or a cut.
- **Why:** The input chooses both how many items there are and how long the value or the text so far is, so the time or
  the memory grows with their product, and a document of a few hundred bytes stalls the review of it.
- **Use:** `xml_reader:declares_long_namespace`, which either reader of untrusted XML asks before the parse that copies
  a namespace into each name that uses it, since a handler of that parse is called too late to refuse one.
- **Guard:** `skills/ejryan89-skill-core/scripts/test_xml_reader.py::NamespaceTests`,
  `skills/ejryan89-code-review-core/scripts/test_review_documents.py::RefusalTests`, and
  `skills/ejryan89-code-review-core/scripts/test_review_documents.py::ExtractionTests`
- **Search for:** `"".join(` over all that is collected so far, inside a loop or a handler called for each item; a
  `while` that runs a replacement over a whole text until nothing changes; and a chain followed from its start for
  each of its links.
- **Examples:** #4682

### A walk over bindings reads each binding once per question

- **Rule:** A check that follows a name back through the bindings that may reach it keeps one set of the bindings it
  has read for the whole question, never a set per path, whose walk reads a binding again on every path to it, when
  what it learns from a binding depends only on the binding and its scope; a walk that carries state along the path,
  as `_calls_of` carries a partial's arguments, keeps it per path.
- **Why:** A loop that rebinds a name in several branches, each from the name before it, has exponentially many paths
  through its bindings, so a walk per path makes one ordinary scanner stall a validation shard for minutes.
- **Use:** `tests.validation.validation_support:bound_values`, the binding reader, which follows each name once per
  call; `tests.validation.validation_support:resolved_references`, which reads each binding's value once per resolver
  and names nothing through the bindings that lead back to it, so a value read again by another route is the one
  answer it gave; `tests.validation.validation_support:_spread_keywords` and
  `tests.validation.python_checks:_number_types`, which read each dict() call or partial once per question, since a
  union of keywords or types learns nothing from a value read again; and `tests.validation.suite_discovery:_ReaderWalk`,
  which reads each Bash function once per question for each table of functions a shell's -c script extends, the
  table kept once for each content, and again only from a shallower depth, since its depth cut leaves a function
  read at the limit with its calls unread; `tests.validation.python_checks:_PresenceReader.polarities`, which
  reads each name once per question for each truth and each reading of what it holds,
  `tests.validation.python_checks:_PresenceReader._there`, once for each truth, and
  `tests.validation.python_checks:_Handlers.suppress`, once for each depth of scopes, since what a name gives depends
  only on that state; a name bound to its own negation is read at both truths, since that binding gives the name the
  truth opposite to the one it read; `tests.validation.exit_tables:CodeReader.returns`,
  `tests.validation.exit_tables:CodeReader.assigned`, and `tests.validation.exit_tables:CodeReader.parameter`, which
  read a function, a local's value, or a parameter once in each scope
  `tests.validation.exit_tables:CodeReader.scope` keeps, whatever pass reaches it, one for each function and the
  argument expressions one call site gives it, so the scopes are bounded by the call sites the source holds times the
  functions each can name, never a product over parameters, with each parameter read in every scope that called its
  own, a late caller running again only the reads that asked its scope's callers, on what they have not read, and
  each read waiting its turn on the reader's list rather than nesting on Python's stack; and
  `tests.validation.exit_tables:CodeReader.callables`, which answers each called expression in each scope once for
  every call, a strongly connected group at a time from a stack of its own, the answer kept until a late caller of a
  scope the group asked can change it, since what a group answers depends only on its values and their callers; and `tests.validation.validation_support:CallableResolver._imported`, which reads
  each name once per question, since whether a name reaches an import depends only on the name and the scope that
  owns it, and the answer is an any, so a name read again either reached none or is still on the path;
  `tests.validation.skill_scripts:CommandReader.program_literals`, which reads each name, function, collection,
  attribute, and parameter once per question for each cut, the placeholders a % format or a .format() call above it cuts its
  sources' text at, since what a key gives depends only on the key and that cut and the answer is a union of
  sources, a key on the path under any cut being a cycle, and still gives at each expression that reaches a key
  already read the Unreadable it places there; and `tests.validation.python_checks:_ClassBases.reached`,
  `tests.validation.python_checks:_InheritedLibraries.bound`, and `tests.validation.markdown_links:_suite_tests`,
  which read each re-exported name, class, or test class once per question, since each answer is a union; and, for a
  new walk, `memoized_walk:MemoizedWalk`, which reads each node once per question wherever its answer would come out
  the same, so every answer is the one a walk per path gives, cycles included, and cuts a cycle by what each node is
  under way as, as `runtime_support:carried_needs`, the refusal-step policy's
  printed-text and asserted-line readers, the duplication policies' static-text and containment readers,
  `tests.validation.validation_support:path_parts`, `tests.validation.validation_support:CallableResolver.aliases`,
  suite discovery's path keys, and the upgrade-notes check's contract values walk
- **Guard:** `tests/validation/python_checks.py::PythonChecksPolicies::test_no_walk_carries_its_visited_set_per_path`,
  with fixtures in `tests/validation/test_python_checks.py::test_walk_policy_refuses_a_recursion_that_carries_its_visited_set_per_path`
  and `tests/validation/test_python_checks.py::test_walk_policy_passes_the_same_walk_with_a_memo_or_a_walk_allowed_entry`,
  `skills/ejryan89-skill-core/scripts/test_memoized_walk.py::test_a_diamond_ladder_reads_each_node_once`,
  `skills/ejryan89-skill-core/scripts/test_memoized_walk.py::test_every_answer_of_every_small_graph_asked_in_turn_is_the_per_path_one`,
  `tests/validation/test_duplication.py::test_two_loops_that_iterate_each_other_s_names_end_and_are_read_as_before`,
  `skills/ejryan89-skill-core/scripts/test_runtime_support.py::test_a_diamond_ladder_of_invoked_skills_reads_each_skill_once`,
  `tests/validation/test_refusal_steps.py::RefusalStepFixtures::test_a_ladder_of_functions_each_returning_the_next_twice_reads_each_function_once`,
  `tests/validation/test_refusal_steps.py::LooseRefusalAssertionFixtures::test_a_name_bound_to_a_name_read_twice_is_followed_once_per_binding`,
  `tests/validation/test_duplication.py::test_a_name_bound_twice_to_the_next_at_each_rung_is_followed_once_per_key`,
  `tests/validation/test_duplication.py::test_a_name_bound_to_a_sum_of_the_next_twice_reads_each_binding_once`,
  `tests/validation/test_python_checks.py::test_json_write_policy_reads_each_binding_of_a_rebound_loop_variable_once`,
  `tests/validation/test_validation_support.py::test_resolved_references_read_each_binding_of_a_rebound_loop_variable_once`,
  `tests/validation/test_shell_readers.py::test_command_reader_follows_each_name_of_a_rebound_loop_variable_once`,
  `tests/validation/test_validation_support.py::test_resolved_calls_spread_a_dict_call_that_rebuilds_itself_once`,
  `tests/validation/test_python_checks.py::test_int_parse_policy_reads_a_partial_that_rebuilds_itself_once`,
  `tests/validation/test_exit_tables.py::test_a_local_that_rebinds_itself_from_itself_is_read_once`,
  `tests/validation/test_exit_tables.py::test_a_called_local_that_rebinds_itself_from_itself_is_read_once`,
  `tests/validation/test_suite_discovery.py::test_the_pipe_race_policy_reads_each_function_of_ones_that_call_each_other_once`,
  `tests/validation/test_python_checks.py::test_presence_policy_reads_each_name_of_a_chain_once_per_question`,
  `tests/validation/test_exit_tables.py::test_a_function_given_the_same_expressions_in_different_scopes_is_read_in_each`,
  `tests/validation/test_exit_tables.py::test_a_recursion_that_passes_its_parameters_round_is_read_in_each_turn`,
  `tests/validation/test_exit_tables.py::test_the_reader_keeps_a_scope_for_each_function_a_call_site_names_and_reads_a_pass_per_late_caller`,
  `tests/validation/test_exit_tables.py::test_a_call_through_a_table_keeps_a_scope_for_each_function_it_can_name`,
  `tests/validation/test_exit_tables.py::test_the_reader_reads_calls_and_bindings_deeper_than_python_s_recursion_limit`,
  `tests/validation/test_exit_tables.py::test_a_function_two_arguments_pass_on_from_one_scope_is_looked_up_there_once`,
  `tests/validation/test_exit_tables.py::test_a_late_pass_reads_only_what_its_late_callers_reach_and_each_called_expression_is_answered_once`,
  `tests/validation/test_validation_support.py::test_callable_resolver_reads_each_name_of_a_two_branch_attribute_chain_once`,
  `tests/validation/test_shell_readers.py::test_command_reader_reads_each_name_of_a_two_branch_chain_once`,
  `tests/validation/test_shell_readers.py::test_command_reader_answers_names_and_functions_that_lead_back_to_themselves`,
  `tests/validation/test_shell_readers.py::test_command_reader_reads_each_name_of_a_chain_cut_in_one_branch_once_per_cut`,
  `tests/validation/test_shell_readers.py::test_command_reader_reads_a_key_again_under_each_cut_that_reaches_it`,
  `tests/validation/test_python_checks.py::test_ctypes_policy_reads_each_class_of_a_diamond_of_bases_once`,
  `tests/validation/test_python_checks.py::test_ctypes_policy_reads_each_module_of_a_two_way_re_export_chain_once`,
  `tests/validation/test_markdown_links.py::CitedTestPolicy::test_a_diamond_of_test_classes_is_read_once_per_class`
- **Search for:** a method that calls itself on each value `bound_values(` or `resolved_references(` returns, carrying
  `seen | {` or `seen: frozenset[` down the recursion rather than one `set` for the question; a check whose time grows
  with the branches of a loop that rebinds a name from itself, as `after = index + 1` in each branch of a scanner, or
  `node = node.parent` in each branch of a tree walk; a walk that follows a value which reads its own name, as
  `options = dict(**options)` in a loop, with no set at all; and a walk over a table of functions that keeps the
  functions it is in per path, which grows factorially with functions that call each other; and a walk over a
  class's bases or over the modules a name may reach, which fans out at a diamond of bases or at two modules of one
  name. A walk whose answer is changed on its way up by what reached it, as a % format or a .format() call cuts a command's
  text, keys what it has read by that change too, and keeps one record for the question rather than a copy at each
  change, whose reads double again with each link. A hit in `validation_support.py`'s `_calls_of` is the accepted
  per-path walk, which carries a partial's arguments along each path. A walk whose answer names the path it took, as
  an attribute chain does, keeps one answer per binding by the strongly connected group it lies in, as
  `resolved_references` does, since remembering only what it has read leaves its answers depending on the route. The
  per-path walk policy refuses the plain forms, a recursion given `seen | {...}` or a copy of its own parameter, and
  a set added to before a recursive call and taken out in a `finally`; a walk whose state must be per path, as
  dotnet-dependencies' path finder keeps the chains it prints, states why and what bounds it in `WALK_ALLOWED`.
- **Examples:** #2859, #2871, #2877, #2882, #2897, #3178

### A reader that numbers many positions of one text reads its line starts once

- **Rule:** A reader that numbers many positions of one text reads the text's line starts once and takes each
  position's line from them, never by counting the line breaks, or splitting the text, from its start once per
  position, and never builds the starts itself from a line-break pattern.
- **Why:** Counting from the text's start for each position takes time that grows with the square of the text, so a
  check that is quick on a short body stalls a validation shard, or a script, on a long one.
- **Use:** `text_lines:line_starts`, where each line of a text starts, at CR, LF, and CRLF or at the breaks a caller
  passes, as `text_lines:LINE_FEED` for a file Bash reads; `text_lines:line_index`, the line a position stands on
  among them.
- **Guard:** `tests/validation/line_numbering.py::LineNumberingPolicies::test_no_reader_counts_line_breaks_from_a_text_s_start_once_per_position`,
  with fixtures in `tests/validation/test_line_numbering.py::test_a_count_from_a_text_s_start_once_per_position_fails`
  and `tests/validation/test_line_numbering.py::test_a_count_that_runs_once_or_from_elsewhere_passes`
- **Search for:** `.count("\n", 0, <match>.start())` or `.count(chr(10), 0, …)` inside a `for` loop, a `while` loop,
  or a comprehension, or in a function such a loop calls, as a `line_of(text, index)` helper; `text_lines(`,
  `.splitlines()`, `.split("\n")`, or `len(…lines(…))` of `text[:pos]` per item; `LINE_BREAK.findall(text, 0, pos)`
  or `re.findall("\n", text[:pos])` per item; and `[0, *(match.end() for match in` a line-break pattern's
  `finditer`, `re.finditer("\n", text)` among them, which builds the starts `line_starts` gives. A
  count from the previous position, as `text.count("\n", position, match.start())` with `position` moved to each
  match, reads the text once and is no hit; neither is a count within each span of a text, as `text[a:b].count("\n")`,
  nor a count of each whole text of many.
- **Examples:** #3013, #3014, #3037

### A pattern reads each run of its text once

- **Rule:** A regular expression that reads text somebody else writes reads each run of characters once, whether or not
  it matches: by a possessive repeat, `[ \t]*+`, where nothing after it needs a character back; by reading a value to
  its last character that is no blank, `(?:.*[^ \t\n])?`, in place of a lazy `(.*?)[ \t]*`; or by a lookbehind that
  refuses a start inside a run, and then, where the match opens later in the run, a possessive repeat up to its opener.
  None is built from such text: a wildcard's literal pieces are found in order instead.
- **Why:** Where two repeats share a character, or a search starts again inside a run, the time grows with the square of
  the run, and with several wildcards as a higher power, so one line of a pull request stalls the review of it.
- **Use:** `test_pattern_shapes:assert_known_shapes`, which a suite gives its own module that reads such text, with why
  each pattern it leaves flagged costs nothing; `test_pattern_shapes:shapes`, a pattern's repeated reading, read from its
  parsed form;
  `test_pattern_shapes:whole_line_shapes`, the same for a pattern held to its whole text;
  `test_pattern_shapes:assert_matched_alike`, which holds a pattern spelled again to the one it replaced over each text
  given, as `test_pattern_shapes:short_texts` gives every short one of the characters that decide it.
- **Guard:**
  `skills/ejryan89-skill-core/scripts/test_pattern_shapes.py::test_the_class_a_modules_hold_no_backtracking_shape_but_those_known`,
  `skills/audit-skill/scripts/test_skill_inventory.py::test_no_pattern_reads_a_run_of_a_skill_s_text_again`,
  `skills/audit-skill/scripts/test_audit_findings.py::test_no_pattern_reads_a_run_of_a_report_s_text_again`,
  `skills/audit-ai-config/scripts/test_audit_ai_config.py::test_no_pattern_reads_a_run_of_a_repository_s_text_again`,
  `skills/curate-agent-memory/scripts/test_memory_audit.py::test_no_pattern_reads_a_run_of_a_memory_s_text_again`,
  `skills/ejryan89-code-review-core/scripts/test_review_reviewers.py::test_no_pattern_reads_a_run_of_a_reviewed_repository_s_text_again`,
  `tests/tools/test_release_notes.py::test_no_pattern_reads_a_run_of_a_commit_s_notes_again`,
  `.claude/skills/shepherd-pull-requests/scripts/test_shepherd_pull_requests.py::test_no_pattern_reads_a_run_of_a_pull_request_s_body_again`,
  `skills/dotnet-dependencies/scripts/test_sdk_why.py::test_no_pattern_reads_a_run_of_the_sdk_s_output_again`,
  `skills/dotnet-format/scripts/test_run_dotnet_format.py::test_no_pattern_reads_a_run_of_the_formatter_s_output_again`,
  `skills/ejryan89-skill-core/scripts/test_analyzer_config.py::test_a_property_line_s_blanks_are_read_once`,
  `skills/ejryan89-skill-core/scripts/test_markdown_sections.py::test_a_delimiter_row_s_blanks_are_read_once`,
  `tests/tools/test_release_notes.py::test_a_field_line_s_blanks_are_read_once`, and
  `skills/audit-skill/scripts/test_skill_inventory.py::test_a_grant_searches_a_command_once_for_each_piece_between_its_wildcards`
- **Search for:** `(.*?)\s*` or `(.*?)[ \t]*` before `$` or in a `fullmatch`; a repeat that opens a searched pattern, as
  `\s*&&`; and `".*".join(` or an f-string handed to `re`.
- **Examples:** #4016, #4018, #4024

### A path taken from input is judged inside its tree before anything opens it

- **Rule:** A path taken from input is judged inside its tree lexically, then resolved, then probed for a link, before
  anything opens it.
- **Why:** A parent segment, a link, or an absolute path otherwise leads a reader or a writer outside the tree it was
  given.
- **Use:** `path_containment:refusal`, which judges an entry from input as written, as resolved, and through the link
  probe, and names why; `path_containment:within`, the one comparison of a path with its tree, which every other
  containment test calls on paths it has made absolute or resolved; `path_containment:relative_within`, the path
  relative to its tree from the forms `path_containment:within` compares, never a relative_to of the paths as given; `path_containment:may_lie_in`, for a check where inside means refuse, which takes a spelling that differs from the tree's by case, as NTFS's letter table or Unicode's case folding maps it, or by composition for it; `path_containment:may_begin_as`, for one that also refuses whatever is kept beside a file under its name and more; `path_containment:refused_in` and `path_containment:overlaps`, the form such a check takes, which judge a path as given and as resolved, so a refusal by containment calls one of them, never the spelling comparison `path_containment:within`; `path_containment:posix_within` for a repository
  path a listing gives; `diff_paths:snapshot_path` and `diff_paths:unsafe_snapshot_name`, which hold a snapshot's
  readers and its writer to the same written rules; `path_containment:named_path`, which reads a parent
  segment in a path the user names as the system opens it, before a tree is chosen from it; `dotnet_solution:refusal` and
  `dotnet_format_targets:listed_refusal`, which compare through it a
  path a solution or a file list names; `link_probe:is_plain_file`, `tools.checkout:checkout_root`,
  `memory_audit:bare_name`.
- **Guard:** `tests/validation/duplication.py::DuplicationPolicies::test_path_containment_is_the_one_containment_test`,
  `skills/ejryan89-skill-core/scripts/test_path_containment.py::NamedPathTests`,
  `skills/ejryan89-skill-core/scripts/test_path_containment.py::RefusalTests`,
  `skills/ejryan89-skill-core/scripts/test_path_containment.py::RefusedInTests`,
  `skills/ejryan89-skill-core/scripts/test_path_containment.py::ExtendedPrefixTests`,
  `skills/ejryan89-skill-core/scripts/test_diff_paths.py::SnapshotPathTests`,
  `skills/ejryan89-code-review-core/scripts/test_adversarial_inputs.py::test_the_writer_leaves_out_exactly_the_names_a_snapshot_reader_refuses`,
  `skills/dotnet-format/scripts/test_dotnet_format_targets.py::ListedRefusalTests`,
  `skills/curate-agent-memory/scripts/test_memory_audit.py::ReindexTests::test_a_target_with_a_parent_segment_is_never_read`,
  `tests/tools/test_plugin_canary.py::test_an_installed_plugin_the_canary_cannot_place_in_the_home_is_refused_by_name`,
  `tests/tools/test_checkout.py::test_every_tool_that_takes_root_parses_it_with_checkout_root_and_the_module_names_it`
- **Search for:** `root / name` or `joinpath(*` where the operand comes from input and no `refusal` judged it first;
  `within(` on a path from input with no lexical check before it; `within(` in a check where inside means refuse; `is_relative_to(`, `commonpath(`, `in` a path's
  `.parents`, a `startswith(`, `find(`, `removeprefix(`, slice, regular expression, or glob of a folder built to end
  in a separator, a `relpath(` or a `relative_to(..., walk_up=True)` checked for `..`, or a `relative_to(` inside a
  `try` or a `contextlib.suppress` that turns its `ValueError` into an answer, outside `path_containment.py`, which
  the guard refuses unless a `CONTAINMENT_ALLOWED` entry states why; a second judge of a path from input, such as a
  snapshot reader's own segment rules, that leaves out a rule `written_refusal` holds, a reserved device name or a
  trailing dot or space, or a writer and its readers whose rules differ in either direction; a `.resolve()`
  compared as text with a path that was not resolved, where Windows may add its extended-length prefix to one; a path
  built from a judged one and then written, such as a lock in a folder beside the file, that is not judged itself.
- **Examples:** #1780, #1782, #1818, #1905, #2050, #2195, #2196, #2226, #4958

### Every check comes before the first write

- **Rule:** A step validates everything it can before it writes anything, and before it starts long work whose result
  it writes last, and a refusal leaves nothing behind.
- **Why:** A refusal after a write leaves a half-made output or a changed home the next run trips over, and one after
  long work, such as many GitHub searches or a set of reviewers, throws the work away.
- **Use:** `atomic_file:replace_bytes`, `atomic_file:refuse_unwritable`, `atomic_file:refuse_unreplaceable`,
  `review_archive:refuse_unrecordable`, `review_io:atomic_write_json`.
- **Guard:** `tests/deployer/test_invariants.py::RefusalBeforeMutationGuardTests::test_a_refusal_raised_after_the_deployment_changed_the_home_fails_the_test`,
  `tests/malformed_input/test_malformed_input.py::test_failure_names_a_write_before_a_refusal_an_escape_and_an_undocumented_acceptance`,
  `tests/deployer/test_invariants.py::RefusalBeforeTheFirstWriteTests::test_every_root_refuses_a_backups_folder_it_could_not_keep_a_copy_in`,
  `tests/deployer/test_rendering_locking.py::LockTests::test_a_read_only_manifest_is_refused_before_the_first_change_and_by_the_dry_run`,
  `skills/curate-agent-memory/scripts/test_memory_audit.py::DeleteTests::test_a_read_only_memory_among_several_is_refused_before_any_is_deleted`,
  `tests/malformed_input/test_faults_directory.py::test_each_command_refuses_a_directory_in_a_file_s_place`, which
  compares the home, the work folder, and each output a driver names before and after every refused run of every entry point,
  `tests/malformed_input/test_faults_unchangeable.py::test_each_command_refuses_a_read_only_file_it_changes_before_its_first_change`,
  which makes each file but the first that each driven command changing several files changes read-only, or the one file a command changing one in place changes,
  and each file a command writes only once GitHub answers,
  and `tests/malformed_input/test_change_places.py::test_every_place_that_changes_a_file_is_held_or_named_not_held_and_every_row_a_place`,
  which holds every place a skill's script changes a file in, and a repository tool a tracked one, to such a command or
  a reason it changes no file a refusal must leave as it was
- **Search for:** a `mkdir(parents=True` or `mkdtemp(` in `tools/` before the arguments are checked; a write before a
  `raise` of the step's refusal class; a check that runs only where the path is first used, after earlier writes, such
  as a destination judged in the step that creates it; a refusal added to a write the commit makes, such as
  `fsops.write_atomic`'s, with no check of the same target in the plan; an `unlink(`, `rename(`, or `replace_text(` in
  a loop over several files whose refusals do not ask `atomic_file:is_read_only`, which Windows refuses to delete or
  replace; a command that asks GitHub, starts a model, or prompts the user, and then writes a file it was named or keeps,
  with no `atomic_file:refuse_unwritable` of that file before the work.
- **Examples:** #1396, #1855, #1876, #1911, #2184, #2210, #2223

### A preview reads what the run refuses on before it answers

- **Rule:** A dry run or other preview reads every state its run refuses on, in the run's order, before it gives any
  answer, so it refuses what the run would refuse.
- **Why:** A preview that answers before the read that refuses, such as reporting a pending recovery, promises a run
  that stops, and sends the user to the step that fails.
- **Use:** `deployer.lock:check_holder`, which judges a lock already there as `deployer.lock:acquire` does and holds nothing past the call,
  `deployer.pipeline:_reject_other_checkout`, which reads the manifest and refuses another checkout, and
  `deployer.journal:check_manifest_beside_runs`, which refuses a run's journal beside no manifest: the deployment's
  checks before it recovers, which `deployer.pipeline:_dry_run` makes first too, in the deployment's order, beginning,
  for a preview that takes the source over, with `deployer.source:reject_linked_worktree`, which the deployment runs
  before its lock whatever the flag. For the recovery step itself, `deployer.journal:pending_runs` runs recovery's own
  steps, in recovery's order, against `deployer.recovery_io:PreviewIO`, which holds each move and deletion in memory,
  so a run recovery would stop on is refused, with the lines its recovery will print, before
  `deployer.report:stop_for_pending_recovery` promises it. For the writes, `deployer.platform_support:refused_write`
  asks whether this account can write at a path, writing nothing: `deployer.lock:check_holder` asks it of the lock,
  `deployer.journal:refuse_unwritable` of every other place whose refusal would stop the run, in the order it writes
  them, and `deployer.recovery_io:PreviewIO` and `deployer.journal:pending_runs` of those that would stop a recovery.
- **Guard:** `tests/deployer/test_state_files.py::StateFileTests::test_a_dry_run_refuses_each_state_the_deployment_refuses_before_recovery_pending_run_or_not`,
  a table of each state the deployment refuses before it recovers, each with a pending recovery beside it and without,
  `tests/deployer/test_source_validation.py::OtherCheckoutTests::test_a_dry_run_with_take_over_source_from_a_linked_worktree_is_refused_as_the_deployment_refuses_it`,
  and `tests/deployer/test_recovery_preview.py::PendingRunPreviewTests`, each form recovery refuses after a step that
  changes the tree, refused by the dry run with recovery's own lines and the home unchanged, and
  `tests/deployer/test_write_access.py::WriteAccessTests`, each place this account cannot write, refused by the dry run
  with the deployment's line
- **Search for:** a `return` in `_dry_run` or another preview before a check its run makes first, such as
  `stop_for_pending_recovery(` before `check_holder(` or `_reject_other_checkout(`, or a preview of a step that judges
  each step against the tree as it stands rather than the tree the steps before it would leave; a `--dry-run` branch
  taken before a check the full run takes, such as the lock a preview never acquires but must still judge; an option a
  preview newly accepts, such as `--take-over-source`, whose run makes a check the preview skips, such as `_claim`'s; a
  preview of a run that writes, made without asking whether it can write there.
- **Examples:** #2293, #2313, #3377, #3387

### Two answers that must agree come from one place

- **Rule:** Where a document, a docstring, or a printed line says one command shows what another does, one function
  gives both answers, or a test runs both on each kind of input either treats specially. Where two parts of one tool
  decide the same thing, such as which files are read or which values are accepted, they decide it in one place.
- **Why:** Each part passes its own tests while the two disagree: the command a user asks first promises what the other
  does not do, or a tool names a file as a source that its reading step never read.
- **Guard:** `skills/ejryan89-code-review-core/scripts/test_review_pipeline.py::SnapshotSizeTests::test_the_measurement_matches_the_snapshot_prepare_writes`
  and `skills/ejryan89-code-review-core/scripts/test_review_pipeline.py::ReviewerSourceTests::test_validation_shows_a_title_route_as_a_review_takes_it`,
  each of which holds one pair of commands;
  `skills/audit-ai-config/scripts/test_mcp_handshake.py::HandshakeTests::test_a_server_only_claude_code_skips_is_a_config_error_and_still_started`
  and `skills/audit-ai-config/scripts/test_audit_ai_config.py::LayoutsOutsideTheSchemeTests::test_a_nested_file_a_copilot_surface_reads_and_cannot_is_an_inventory_error`,
  which hold two parts of one tool to one list of server types and one reading of each file. Nothing finds a new pair,
  so a review asks for its function or its test.
- **Search for:** `rg -n "as .?(prepare|check|finalize|the (deployment|run)).? (does|reads|refuses|takes|would)"` in a
  document, a docstring, or a comment, with neither a function both call nor a test that runs both; in one tool, a
  second list of the file names or values another of its functions reads or accepts.
- **Examples:** #4953, #4954, #4955, #4962

### A re-check compares with the first read its answer rests on

- **Rule:** A run that holds no lock and looks again for a change made while it read takes what it compares from the
  first read its answer rests on, never from a later read of the same state.
- **Why:** A change that lands between the first read and a later one leaves the later read, and every look after it,
  agreeing, so the run answers from a decision the first read made on a state that is gone.
- **Use:** `deployer.journal:dry_run_baseline`, which takes the manifest's digest from
  `deployer.pipeline:_reject_other_checkout`'s read, the dry run's first, the one that decides which checkout owns the
  source, and lists the run folders before any check judges one, and
  `deployer.journal:refuse_a_deployment_meanwhile`, which compares what is there with it at the end and before the
  dry run refuses what it read.
- **Guard:** `tests/deployer/test_dry_run_race.py::DryRunOwnershipRaceTests`, a takeover from a second checkout, and a
  rewrite of the manifest, each committed right after the ownership read, each refusing the dry run; and
  `tests/deployer/test_dry_run_race.py::DryRunBaselineRaceTests`, a deployment committed or interrupted after each of
  the dry run's first reads, none meeting a plan; and `tests/deployer/test_dry_run_race.py::DryRunRefusedPlanRaceTests`,
  a deployment running or killed as the dry run meets what it refuses, none meeting that refusal's advice.
- **Search for:** a digest, a listing, or a stamp a run without the lock compares at its end, taken from a read other
  than its first of that state; a second `manifest.load(` in the dry run whose result the re-check compares; a
  baseline taken after a check that already decided from the same state.
- **Examples:** #4424

### A decision another process acts on is made again where it acts

- **Rule:** When one process reads a state and another acts on what it read, the one that acts reads the state again
  under its own lock and refuses when the decision no longer holds, and the first passes it the decision to check, never
  an instruction to skip the check.
- **Why:** Another session can change the state between the read and the act, as a user's pin made after the update read
  its own was replaced without being named.
- **Use:** `deployer.pipeline:_refuse_unpinning`, which decides whose the pin is from the manifest read under the lock,
  through `deployer.source_ref:replaceable_release_pin`, when update-coding-agent-skills passes the option that lets it
  move only its own pin, rather than the one that replaces any; and, for a file another program saves without a lock,
  the check that `atomic_file:replace_bytes` and `deployer.fsops:write_atomic` take, run before every try of the
  replace.
- **Guard:** `tests/deployer/test_deploy_at.py::DeployAtTests::test_unpin_release_over_a_users_pin_made_since_the_updates_check_is_refused_until_unpin`,
  `skills/ejryan89-skill-core/scripts/test_atomic_file.py::ReplaceRefusedForAMomentTests::test_a_check_runs_before_every_try_so_a_save_made_during_a_wait_is_kept`,
  `skills/repo-cleanup/scripts/test_repo_cleanup_moved_tip.py::CommitWhileDeletingTests::test_a_worktree_s_branch_keeps_a_commit_made_as_the_worktree_is_removed`,
  `skills/repo-cleanup/scripts/test_repo_cleanup_leftovers.py::LeftoverTests::test_a_confirmed_orphan_whose_contents_changed_since_the_sweep_is_kept`
- **Search for:** an option that overrides a refusal, such as `--unpin`, `--force`, or `branch -D`, that a script
  passes to another program because of what an earlier command printed, where no user gave it; a comment saying the
  program started later refuses a state that the option passed to it lets through; a file a person or another
  program also saves, replaced with content built from an earlier read of it, with no comparison, or with one made
  before the replace rather than in its `check`; a confirmation that hands the step that acts only a path or a name,
  where the thing there can have changed since it was offered; `"branch", "-D"` after a check of the branch's tip,
  where `"update-ref", "-d"` given the commit checked refuses a tip that moved; a step run again after an interruption
  that takes what it finds at a recorded path without asking whether it is its own.
- **Examples:** #3375, #4921, #4924, #4951, #4959

### A bound on a file's size holds on the bytes read

- **Rule:** A reader that refuses a file past a size reads at most that size and one byte more, and refuses on what it
  read, whatever the file's status said before it was opened.
- **Why:** A file that grows between the status and the read is read whole, so a bound checked on the status alone
  does not hold for a file a writer can still append to, such as a reviewer's result.
- **Use:** `review_io:read_text_at_most` for text, and `dotnet_solution:read_bounded` or
  `tree_reader:TreeReader.contents` for bytes, given the caller's bound, each reading one byte past its bound and
  refusing a file that holds it, the last two with `dotnet_solution:FileTooLarge`, which a caller can answer apart from
  any other `dotnet_solution:FileRefused`.
- **Guard:** `skills/ejryan89-code-review-core/scripts/test_review_io.py::ReadJsonTests::test_a_file_that_grows_past_the_bound_after_its_size_is_checked_is_refused`,
  `skills/ejryan89-code-review-core/scripts/test_review_runtime_validation.py::AdapterManifestValidationTests::test_a_local_manifest_that_grows_past_its_bound_after_its_size_is_checked_is_refused`,
  `skills/ejryan89-code-review-core/scripts/test_review_specialists.py::SuiteConditionTests::test_a_closed_line_that_grows_past_its_bound_after_its_size_is_checked_states_no_close`,
  `skills/review-insights/scripts/test_review_guidance.py::ReadTests::test_a_working_copy_that_grows_past_the_read_bound_after_its_size_is_checked_is_not_read`,
  `skills/review-insights/scripts/test_review_guidance.py::ReadTests::test_a_working_copy_over_the_read_bound_is_read_to_one_byte_past_it_and_no_further`,
  `skills/review-document/scripts/test_review_document.py::LooseFileTests::test_a_document_over_the_limit_whose_status_understates_it_is_read_to_one_byte_past_it_and_refused`
- **Search for:** an `st_size` compared with a bound before a `read_text(`, a `read_bytes(`, or a `.read()` given no
  size, with no check of the length read; and one before a reader whose own bound is larger, such as
  `TreeReader.contents` given no `maximum_bytes` under a bound below `dotnet_solution:READ_LIMIT_BYTES`.
- **Examples:** #4348

### A folder whose contents a later step trusts is one no other account can swap

- **Rule:** A folder a script makes and later reads back, such as a run's prompts, results, or snapshot, lies below
  folders no other account can rename or replace, judged on its path resolved through every link and `..`, and the
  run is refused, naming the folder, before anything is made in one that fails.
- **Why:** Owner only says nothing about the folders above, and whoever can rename one may put a tree of their own in
  its place between a write and a read, as a `TMPDIR` set by hand below a shared folder that is not sticky allows.
- **Use:** `private_folder:temporary_directory`, the folder every temporary folder or named file a skill's script
  makes is given; `private_folder:main`, its command, which names that folder to a Bash script before its mktemp;
  `private_folder:ensure` for a folder of fixed name kept across runs; `private_folder:ancestry_refusal`, the one
  judgment of the folders above.
- **Guard:** `tests/validation/skill_scripts.py::SkillScriptsPolicies::test_skill_scripts_name_the_folder_of_each_temporary_folder_or_file`,
  `tests/validation/test_skill_scripts.py::SkillScriptsFixtures::test_a_temporary_folder_or_named_file_left_to_tmpdir_is_refused_and_one_given_its_folder_passes`,
  `tests/validation/test_skill_scripts.py::SkillScriptsFixtures::test_a_write_or_a_judged_variable_that_reaches_the_temporary_directory_unjudged_is_refused`,
  `skills/ejryan89-skill-core/scripts/test_private_folder.py::TemporaryDirectoryTests`,
  `skills/ejryan89-skill-core/scripts/test_private_folder.py::TemporaryDirectoryCommandTests`,
  `skills/ejryan89-code-review-core/scripts/test_review_pipeline_prepare.py::InitialReviewTests::test_a_temporary_directory_below_a_shared_folder_that_is_not_sticky_holds_no_run`,
  `tests/tools/test_mutation_gate.py::JudgedFolderFixtures`
- **Search for:** a temporary folder made through a call the policy cannot resolve, or handed to a command a function
  starts later, such as a method of `GitClient`; a Bash variable set by `read`, `mapfile`, `readarray`, `for`,
  `printf -v`, `getopts`, `eval`, or a nameref, assigned again by a loop, or read by a function called before its
  assignment; the temporary directory named by `${!name}`, `printenv`, or `getconf`; a PowerShell variable named by a
  wildcard or a partly literal name, or the table `GetEnvironmentVariables()` returns, kept and read later, each a
  limit "Working files" in `docs/adding-a-skill.md` names; and a
  converted folder whose own suite does not record the `dir` it is given with
  `test_private_folder:recording_temporary_folders`, since the policy reads the call, not the folder a run makes.
- **Examples:** #2756, #2793, #2796, #2817, #2833, #2834

### What one step accepts, every later step can read and write

- **Rule:** A value a step accepts is one every later step can write and read back, so a reader refuses what the
  writer cannot hold, such as a non-finite number or text UTF-8 cannot encode, and a writer refuses a file larger than
  its reader reads.
- **Why:** A value the first step accepted and a later one cannot write ends the run part-way, after state has
  changed.
- **Use:** `json_writer:dumps` for JSON text and `json_writer:write` for a JSON file, which refuse a non-finite
  number, a lone surrogate, and what `json_reader:loads` refuses on the read-back, by name, at the write;
  `review_io:atomic_write_json`, which writes through them and refuses a file larger than the bound its
  reader gives `review_io:read_json`, the same one when neither names it; `typed_fields:FieldReader`; and
  `json_reader:loads`, which refuses a number too large for a float before it becomes an infinity the writer refuses,
  and a lone surrogate the writer cannot encode.
- **Guard:** `skills/ejryan89-skill-core/scripts/test_json_writer.py::RefusalTests`,
  `skills/ejryan89-skill-core/scripts/test_json_reader.py::RefusalTests::test_a_number_that_overflows_to_an_infinity_is_refused_whatever_its_sign_or_nesting`,
  `skills/ejryan89-skill-core/scripts/test_json_reader.py::AcceptanceTests::test_what_the_reader_accepts_the_writer_writes`,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_json_writer_is_the_one_writer_of_json`,
  `tests/validation/test_python_checks.py::test_json_write_policy_refuses_a_json_write_outside_json_writer`,
  `skills/ejryan89-code-review-core/scripts/test_review_io.py::ReadJsonTests::test_content_the_parser_refuses_or_utf8_cannot_hold_is_a_persistence_error`,
  `skills/ejryan89-code-review-core/scripts/test_review_io.py::AtomicWriteTests::test_what_atomic_write_json_writes_read_json_reads_and_a_byte_more_is_refused_leaving_the_file`
- **Search for:** `rg -n "json\.dumps?\(" | rg -v allow_nan=False`; `write_text(json.dumps(`; input written back
  without the later reader's pass.
- **Examples:** #1552, #1634, #1874, #1906, #2006, #2039, #3909

### A record separator is one the data cannot hold

- **Rule:** A listing of names or records another program writes is split on a separator the data cannot hold, NUL
  for git, a script never splits a line it printed to recover a value it already holds, and a fact line a script
  prints holds each value flattened, so no value adds a line or a field.
- **Why:** A name holding the separator, or a path git quotes, is split or misread, and the listing names a file that
  is not there.
- **Use:** `git_client:GitClient.names`, which runs a name listing with -z and splits it on NUL;
  `pr_status:branch_tips`, `dotnet_format_targets:git_paths`; a for-each-ref format joined by %00 and a log format
  joined by %x00; and `text_lines:output_lines`, which git_client gives its callers under the same name and which
  splits git's output on a newline alone, the one byte that ends a line of it, where splitlines() also breaks on
  U+0085, U+2028, and other characters a ref name or a path holds;
  `git_client:output_line`, which takes off only the newline ending a one-line answer, where strip() also drops
  U+00A0 and U+2028;
  `skill_inventory:delegation_lines`, which returns each runtime prompt's line number beside the lines it prints;
  `tools.plugin_canary:Judged`, which carries whether each line the plugin canary prints fails the run beside it;
  `run_dotnet_format:parse_diagnostics`, which splits a formatter's log on a newline alone for the same reason;
  `text_lines:program_lines`, built on output_lines, which splits a program's output, a runtime's skill catalog and
  the canary's records among it, on a newline alone, taking off a carriage return before it, and `tools.claude_stream:events`, which reads Claude Code's
  stream-json output through it for the canaries and the skill evaluations; `flat_text:fact_line`, which flattens every field of a
  tab-separated fact line; and the choke points every stdout line of a shipped or repository skill's scripts passes,
  `flat_text:flat_text`, `flat_text:fact_line`, `console:failed_line`, and `flat_text:single_line`, given a whole
  line or each line of a newline join, as `review_pipeline:_run_enumerate` and `memory_audit:main` print it, and
  `flat_text:document_line`, for a document's own line kept as its file holds it, as `change_skill:print_section`
  prints it, and
  `repo_cleanup:fields_line`, which flattens each field of a line it keeps tab-separated; and
  `name_lists:listed_names`, which joins the names a printed sentence lists by ", ", each holding a comma, a
  semicolon, or a double quote, or beginning with "and ", in double quotes, so no name reads as two or as the count of
  the rest.
- **Guard:** `tests/validation/python_checks.py::PythonChecksPolicies::test_every_git_listing_and_format_separates_on_nul`,
  which refuses a git name listing without -z, a for-each-ref or log format whose fields a byte but NUL joins, and a
  strip() or split() of git's output given no argument, unless its module states why,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_every_program_output_is_split_at_its_line_feeds_alone`,
  which refuses a split of any program's output, git's among it, at anything but a line feed, by splitlines() of its
  text or its bytes or by text_lines, unless its module states why,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_no_module_splits_a_fact_line_it_builds_back_into_fields`,
  which refuses a split of a fact line the module builds, read back into fields inside a branch or a comprehension
  that tests the line for its word, unless its module states why,
  `tests/validation/test_python_checks.py::test_fact_split_policy_refuses_an_unsanctioned_split_and_a_stale_or_self_kept_entry`,
  `tests/validation/test_python_checks.py::test_output_split_policy_refuses_a_split_of_any_programs_output_but_at_its_line_feeds`,
  `skills/ejryan89-skill-core/scripts/test_text_lines.py::test_an_output_line_keeps_every_character_splitlines_breaks_at_but_lf`,
  `tests/validation/test_python_checks.py::test_each_policy_refuses_every_form_its_documentation_names`,
  `skills/ejryan89-skill-core/scripts/test_release_tags.py::LastReleaseTests::test_a_tag_whose_name_holds_a_character_splitlines_breaks_on_is_one_name`,
  `skills/ejryan89-skill-core/scripts/test_git_client.py::ThreeAnswerTests::test_a_path_holding_a_character_splitlines_breaks_on_is_one_path`,
  `tests/tools/test_worktrees.py::CheckoutTests::test_a_checkout_whose_path_holds_a_character_splitlines_breaks_on_is_found`,
  `skills/ejryan89-skill-core/scripts/test_git_client.py::NamesTests::test_names_reads_a_name_holding_a_non_ascii_character_or_a_newline_exactly`,
  `tests/tools/test_mutation_gate.py::test_the_gate_reads_a_changed_module_whose_path_holds_a_non_ascii_character_or_a_newline`,
  `skills/repo-cleanup/scripts/test_pr_status.py::BranchTipTests::test_an_upstream_whose_name_holds_a_bar_is_read_whole`,
  `tests/tools/test_release_notes.py::RangeEntriesTests::test_a_message_holding_any_byte_but_nul_is_read_whole`,
  `skills/dotnet-format/scripts/test_dotnet_format_targets.py::FileListTests::test_every_name_reads_back_as_resolve_writes_it`,
  `skills/audit-skill/scripts/test_skill_inventory.py::ScanTests::test_a_runtime_prompt_in_a_folder_whose_path_holds_a_space_keeps_its_line`,
  `skills/ejryan89-skill-core/scripts/test_flat_text.py::FactLineTests::test_a_field_holding_any_line_or_field_break_stays_one_field_on_one_line`,
  `skills/dotnet-format/scripts/test_run_dotnet_format.py::OneLineFactTests::test_a_saved_file_holding_a_line_separator_is_named_on_one_line`,
  `skills/dotnet-format/scripts/test_csharp_layout.py::OneLineFactTests::test_violations_and_fixes_in_a_name_holding_a_line_break_print_one_line_each`,
  `tests/deployer/test_verify.py::ParsingTests::test_a_codex_catalog_description_holding_a_line_break_other_than_newline_is_part_of_its_line`,
  `tests/deployer/test_verify.py::ConverseTests::test_a_last_error_line_holding_a_line_break_other_than_newline_is_named_whole`,
  `tests/tools/test_runtime_canary.py::RunTests::test_a_line_holding_a_line_break_other_than_newline_is_read_whole`,
  `tests/tools/test_claude_stream.py::test_an_event_holding_a_line_break_other_than_newline_is_one_event`,
  `tests/validation/skill_scripts.py::SkillScriptsPolicies::test_skill_scripts_print_each_line_through_a_choke_point`,
  which refuses a stdout print in a shipped or repository skill's scripts whose text may hold a line break, unless its module's
  allowance states why,
  `tests/validation/test_skill_scripts.py::SkillScriptsFixtures::test_print_choke_point_policy_refuses_a_stdout_line_that_may_hold_a_break`,
  `skills/ejryan89-skill-core/scripts/test_flat_text.py::DocumentLineTests`,
  `skills/ejryan89-code-review-core/scripts/test_review_source.py::CommandTests::test_a_match_or_a_failure_holding_a_line_break_prints_on_one_line`,
  `skills/ejryan89-code-review-core/scripts/test_review_pipeline.py::OneLineFactTests`,
  `skills/review-document/scripts/test_review_document.py::test_a_document_line_holding_a_line_break_prints_on_one_line`,
  `skills/curate-agent-memory/scripts/test_memory_audit.py::test_a_skill_file_holding_a_line_break_prints_on_one_line`,
  `skills/ejryan89-skill-core/scripts/test_name_lists.py::ListedNameTests`
- **Search for:** a name listing whose arguments a function builds from names rather than string literals;
  `", ".join(`, or `', '.join(` inside an f-string, of paths, branches, solutions, tool grants, categories, or other
  names in a refusal or a report line, not through `name_lists:listed_names`, whether of a list, of a comprehension,
  as `", ".join(<item> for ` or `', '.join(<item> for `, or of a map, as `", ".join(map(` or `', '.join(map(`; a name
  such a join shows beside a detail, as a path and its reason, not through `name_lists:listed_name`;
  `split("|")` or
  `splitlines()` on another program's output, git's included where the policy cannot trace it to the call, such as
  output a method's parameter takes through self, a file another module's process start writes, a log another
  process writes that no `OUTPUT_SOURCES` entry declares, or a field of another module's result type; `.split()[`
  or `.partition(" ")` on a fact line in a shape the fact-split policy does not read: a line another module built,
  a split after an early `continue` or `return` rather than inside the `startswith("<FACT> ")` branch, a split no
  `startswith` test guards, such as one that reads the fact's word from its own first field, a split of an attribute
  such as `self.line`, a line built from its word without the space, as `" ".join(("<FACT>", value))`, a test
  through a `match` statement or a `while` loop, a split by `re.split()` or another function given the line, and a
  regex read of the module's own fact line, as `re.match(r"^<FACT> (\S+)", line)`, and a substring read of it, as
  `" <WORD> " in line`, which finds the word inside a quoted value the line holds too;
  `emit(f"` in a script whose output is one fact per line, formatting a path, a name, a title, an exception, or
  another program's output without `fact_line` or `flat_text`, and a `print` the policy does not read: one passed on
  as a value it does not follow, returned by a function, held in a container, bound by `functools.partial` or bound
  conditionally, taken by a method's parameter, a nested function's, `**kwargs`, or an `__init__` the class's own
  body does not define, or stored on, or read on, anything but a method's own `self`, `sys.stdout.write` passed as a
  value, one in a script outside a shipped or repository skill, or one under a `PRINT_ALLOWED` reason; `.strip()` or
  `.split()` with no
  argument on git's output, a ref name read from `symbolic-ref` or `config` most of all; a git subcommand left out of
  the policy's catalogue and run through a wrapper whose name does not say git.
- **Examples:** #1816, #1848, #1862, #1908, #2034, #2187, #2206, #2211, #2214, #2242, #2248, #2564, #3160

### A folder that holds items by their own names keeps its own files under names no item can take

- **Rule:** Where a program writes items under the names its input declares, its own files in the same folder take
  names the input cannot declare, or the input's names are refused, compared as the file system compares them, before
  any change.
- **Why:** An item named like the program's own file is written where that file is, and one overwrites the other.
- **Use:** `deployer.names:safe_name_problem`, which refuses a name that starts with a dot, the form of the staging
  folder's adapter and agent folders and of each root's backup folder and manifest, or that takes a transient
  name's form; `deployer.plan:_declared_assets`, which refuses a shared asset named, in any case, like the run's
  journal, `deployer.names:JOURNAL_FILE`, in the staging folder where each asset is staged under its own name.
- **Guard:** `tests/deployer/test_source_validation.py::test_a_shared_asset_named_like_the_runs_journal_is_refused_before_any_change`,
  `tests/deployer/test_source_validation.py::test_a_name_the_deployer_reserves_for_its_own_files_is_refused`
- **Search for:** a fixed file name joined to a folder that items are also written to under their declared names, as
  `staging_dir / ` beside `staging_dir / logical` in the deployer, or a root's own file beside its items, whose name
  does not start with a dot; a new item kind staged at the staging folder's top level rather than under a dot-named
  folder of its own.
- **Examples:** #2961

### Two spellings are compared as their consumer compares them

- **Rule:** Two spellings of one thing are compared as the program that consumes them compares them: versions by
  number, URLs and paths in canonical form, a path's or a file's name folded as its directory's file system
  folds it, never as the platform's name says, and environment names folded as the platform folds them. A listing is
  sorted by one key on every platform, never by `Path`'s own comparison, which ignores case on Windows alone.
- **Why:** A text comparison takes `1.10` for older than `1.9`, or two spellings of one path for two paths, and a listing
  sorted by `Path`'s own comparison is written and reported in another order on Windows.
- **Use:** `versions:find`, `versions:read`, and `versions:latest`, the one version reader, which reads a version's
  numbers and orders by them; `release_tags:release_order` and `release_tags:highest_release`, a release tag through
  it; `path_keys:path_key`, the one form a path is compared in, which the deployer reaches as
  `deployer.platform_support:path_key`, with `path_keys:name_key`, a name in its directory, `path_keys:name_matches`,
  a listed name against a glob pattern as its directory compares names, and
  `path_keys:same_parts`, a path against a trusted one, asking only the trusted one's directories;
  `path_keys:opens_as`, whether a folder gives an entry when a program opens a fixed name there, which asks the
  folder's file system rather than any key; `path_keys:path_order`, the one key a listing is sorted by, which
  `file_presence:matching` and `file_presence:listed` already use; and `agent_skills:is_skill_file`, a skill's main
  file through it;
  `guidance_record:canonical_url`; `deployer.source:any_case` and
  `deployer.source:refuse_other_spellings`, which find a name the deployer reads spelled in any case on every
  platform and refuse one spelled otherwise; `review_config:validate_repository_identity`, the one form a
  repository identity is compared in, which `review_state:validate_state` keys the state by;
  `github_remote:github_repository`, the one reader of a GitHub repository from a remote's URL, which reads the host
  where git does, so a fragment or query mark ends the authority and what follows it is never the user and the host.
- **Guard:** `tests/validation/duplication.py::DuplicationPolicies::test_repository_copies_only_what_it_sanctions`,
  which fails a version's numbers read by hand outside the version reader, and a path case-folded by hand outside
  the path key, and os.path.normcase of a path or a name anywhere outside the path key's module, and a name compared
  with the Git directory's name by equality other than through the name key, and fnmatch.fnmatch or fnmatch.filter
  anywhere;
  `tests/validation/one_helper.py::OneHelperPolicies::test_a_listing_is_sorted_only_by_its_one_key`,
  `tests/validation/test_duplication.py::SharedFactPolicy::test_a_name_matched_as_the_platform_compares_names_fails_and_one_its_folder_compares_passes`,
  `tests/validation/test_duplication.py::SharedFactPolicy::test_a_name_compared_with_git_by_hand_fails_and_one_keyed_by_its_folder_passes`,
  `skills/ejryan89-skill-core/scripts/test_versions.py::OrderTests::test_versions_order_by_number_never_as_text`,
  `skills/ejryan89-skill-core/scripts/test_path_keys.py::PathKeyTests::test_two_spellings_of_one_path_have_one_key`,
  `skills/ejryan89-skill-core/scripts/test_path_keys.py::PathKeyTests::test_a_case_sensitive_directory_keeps_two_spellings_apart_whatever_the_platform`,
  `skills/ejryan89-skill-core/scripts/test_path_keys.py::PathKeyTests::test_a_folding_directory_makes_two_spellings_one_whatever_the_platform`,
  `skills/ejryan89-skill-core/scripts/test_path_keys.py::CaseSensitiveFolderTests::test_two_hard_links_spelled_in_another_case_leave_the_folder_keeping_case`,
  `skills/ejryan89-skill-core/scripts/test_path_keys.py::NormalizationFormLinkTests::test_two_hard_links_spelled_in_two_forms_are_two_entries`,
  `skills/ejryan89-code-review-core/scripts/test_review_guard.py::WriteTests::test_a_result_spelled_in_another_case_is_refused_where_two_hard_links_share_a_case_sensitive_folder`,
  `skills/ejryan89-skill-core/scripts/test_path_containment.py::WithinTests::test_the_path_judged_is_never_asked`,
  `skills/ejryan89-skill-core/scripts/test_release_tags.py::ReleaseTagTests::test_releases_are_ordered_by_their_numbers_not_their_text`,
  `skills/ejryan89-skill-core/scripts/test_guidance_record.py::test_the_canonical_form_folds_only_raw_github_s_refs_heads_and_the_scheme_and_host_case`,
  `tests/deployer/test_source_validation.py::MetadataValidationTests::test_a_name_the_deployer_reads_spelled_in_another_case_is_refused_by_name_on_every_platform`,
  `skills/ejryan89-skill-core/scripts/test_agent_skills.py::SkillFileTests::test_skill_md_in_another_case_is_the_main_file_only_where_the_folder_folds_case`,
  `skills/ejryan89-skill-core/scripts/test_path_keys.py::OpensAsTests::test_a_letter_beyond_ascii_is_folded_as_the_folder_folds_it`,
  `skills/audit-ai-config/scripts/test_audit_ai_config.py::UnexaminedPathTests::test_a_nested_file_in_another_case_is_audited_only_where_its_folder_folds_case`,
  `tests/validation/skill_layout.py::SkillLayoutPolicies::test_every_skill_file_is_spelled_skill_md`,
  `skills/ejryan89-code-review-core/scripts/test_review_pipeline.py::BatchTests::test_a_state_key_in_another_case_is_that_repository_s_watermark`,
  `skills/ejryan89-code-review-core/scripts/test_review_pipeline.py::BatchTests::test_a_state_holding_one_repository_under_two_spellings_is_refused`,
  `skills/ejryan89-skill-core/scripts/test_github_remote.py::test_a_userinfo_holding_a_fragment_or_query_mark_is_on_the_host_before_it_never_github_com`
- **Search for:** `version in`, `.startswith(version`, `sorted(tags`, or `tags[-1]`; `int(part) for part in` or
  `map(int,` over a `.split(".")`; in a workflow, `grep` or `contains(` on a version; `==` between two paths with no
  normalization, or `os.path.normcase` outside `path_keys.py`, of a whole path or of one name such as `.git`; a
  name compared with `.git`, or with a constant or a class attribute that holds it, exactly or after `str.casefold`,
  or matched by a `case` pattern holding it;
  `sys.platform == "win32"` or `os.name == "nt"` standing for a case-insensitive file system, in a test as in code;
  a fixture that writes two names into one folder that a folding file system makes one, such as `K.dll` and `k.dll`,
  or `Strasse` and `Straße`, which macOS's default APFS also folds together; a glob,
  `fnmatch.fnmatch(`, or `.is_file()` of a fixed file name, which folds case on Windows, beside a dictionary keyed by
  each file's spelling on disk; a dictionary read from a file and keyed by repository identity whose keys pass
  `validate_repository_identity(` but are kept as written, while lookups use the lowercase form it returns; two
  names whose `(st_dev, st_ino)`, `os.path.samestat`, or `samefile` agree taken for one name, which two hard links
  also give; `name_key` compared with a fixed name a program opens, such as `SKILL.md` or `AGENTS.md`, which merges
  names a file system keeps apart and keeps apart ones it folds, rather than `path_keys.opens_as`; a walked entry's
  name compared with such a name by `==`, `!=`, or `in`, which misses the `skill.md` a runtime opens where the folder
  folds case; a URL's user or
  host matched by a character class such as `[^@/]` that lets a `?` or `#` through, which ends the authority where git
  and `urllib.parse.urlsplit` read it; `sorted(` of a list of paths bound earlier, with no `key=`.
- **Examples:** #1556, #1855, #1867, #1909, #2299, #2590, #2614, #2615, #2620, #2662, #2712, #2729, #2747, #2753, #4710

### A child process starts from an environment built for it

- **Rule:** A child process starts from an environment built for it, never the one its parent inherited.
- **Why:** A variable the parent carries, such as git's repository selection or a signed-in token, otherwise reaches
  a child that must not see it. A checker also finds settings on its own, in an options variable, a file above what
  it checks, or the user's configuration folder, and one of them can turn its findings off; and a runtime started in
  a folder outside any repository reads project skills and agents from every folder above it.
- **Use:** `bounded_process:run_bounded`, `bounded_process:without_repository_variables`,
  `tools.mutation_gate:suite_environment`, a checker's one runner: `deployer.render:run_shellcheck`,
  `deployer.render:run_bash_syntax_check`, `tests.validation.toolchain:shellcheck_job`,
  `tests.validation.toolchain:shellcheck_output`, `tests.validation.toolchain:bash_syntax_job`,
  `tests.validation.toolchain:ruff_job`, and `tests.validation.toolchain:mypy_job`,
  `tests.validation.job_pool:program_output` for a validation job's program whose output its caller reads,
  `tests.validation.suite_discovery:PYTEST_ENVIRONMENT` for every pytest the
  runner and the mutation gate start, and for a git that reads content it did not write,
  `bounded_process:isolated_git_environment` with `git_client:NO_REPOSITORY`, which a client its caller makes
  isolated starts every command with, taking no runner that could leave the environment out, so no repository around
  the content and no configuration shapes what git prints; a client that is not isolated refuses a search or
  comparison any of whose arguments spells the no-index option or an abbreviation of it
  (`git_client:reads_no_repository`), reading no option grammar, and takes a search's pattern apart from its arguments;
  for a runtime that reads pull request content, `review_hosts:isolated_copilot_environment`, which keeps none of
  the runtime's own variables but its sign-in; and for a runtime started in
  a throwaway folder, `search_boundary:bound_search`, which makes the folder a git repository of its own, so Copilot
  CLI's and Claude Code's search for project skills and agents ends there
- **Guard:** `tests/validation/python_checks.py::PythonChecksPolicies::test_every_process_starts_without_git_repository_variables`,
  `tests/validation/skill_scripts.py::SkillScriptsPolicies::test_each_checker_starts_only_from_its_runner_and_every_repository_command_is_read`,
  which reads a process start, a mypy or ruff import, and the names it is written with, so a name built at run time
  from pieces is outside what it reads; `skills/ejryan89-skill-core/scripts/test_git_client.py::IsolatedClientTests`,
  `skills/ejryan89-code-review-core/scripts/test_review_source.py::SnapshotIsolationTests`,
  `tests/validation/test_suite_discovery.py::PytestEnvironmentFixtures`,
  `tests/tools/test_mutation_gate.py::RunSuiteFixtures::test_a_test_the_users_environment_would_leave_out_still_kills_the_mutant`,
  `skills/ejryan89-code-review-core/scripts/test_review_hosts_copilot.py::CopilotProcessTests::test_this_processs_copilot_variables_never_reach_the_host`,
  `skills/ejryan89-skill-core/scripts/test_search_boundary.py::BoundSearchTests`,
  `tests/deployer/test_verify.py::VerifyCommandTests::test_a_project_skill_planted_above_the_working_directory_never_stands_in_for_an_adapter`,
  `tests/tools/test_deployable_report.py::DeployableReportTests::test_a_project_skill_planted_above_the_working_directory_never_stands_in_for_an_adapter`,
  `tests/tools/test_runtime_canary.py::SearchBoundaryTests`, `tests/tools/test_runtime_command_lines.py::SearchBoundaryTests`
- **Search for:** `{**os.environ`, `os.environ.copy()`, or `dict(os.environ)` passed as `env=`; a measured or
  sandboxed child started with no `env=`; a checker started anywhere but its runner, or run with no option that stops
  it reading settings outside the repository: ShellCheck without `--norc` and an empty `SHELLCHECK_OPTS`,
  `Invoke-ScriptAnalyzer` without `-Settings`, ruff given a folder without `--no-respect-gitignore`, mypy with
  `MYPYPATH` left set, and a `pytest_command` started without `PYTEST_ENVIRONMENT`, which leaves `PYTEST_ADDOPTS`,
  `PYTEST_PLUGINS`, and plugin autoloading to the user; a runtime started to read pull request content with the
  variables of that runtime the caller set for their own sessions, such as Copilot CLI's `COPILOT_*`; a git command run with its working directory, or `-C`, inside content a pull request or a
  reviewer wrote, such as a review snapshot, through a client that is not isolated; a git started where it must
  write nothing, as a hook's own lookup is, with the environment's
  `GIT_TRACE` or `GIT_REDIRECT_*` variables left set, or without `GIT_TRACE2`, `GIT_TRACE2_PERF`, and
  `GIT_TRACE2_EVENT` set to `0`, which outrank a trace2 target the configuration names; and a Copilot CLI or Claude
  Code started with its working directory in a folder `tempfile.mkdtemp`, `TemporaryDirectory`, or
  `tempfile.gettempdir()` makes, or any folder outside a repository, that `search_boundary:bound_search` has not
  made a git repository of its own.
- **Examples:** #1366, #1396, #1598, #1777, #1861, #2208, #2241, #2246, #2750, #2755, #2776, #2792

### An action on something not proven ours stops

- **Rule:** An action that changes something, such as a merge, a tag move, or a deletion, stops unless the thing is
  proven ours, and unknown ownership is not ours.
- **Why:** An action taken on a guess acts on another person's pull request, branch, or pin.
- **Use:** `deployer.source_ref:is_release_pin`, `deployer.source_ref:replaceable_release_pin`
- **Guard:** `tests/deployer/test_deploy_at.py::DeployAtTests::test_a_pin_whose_tags_git_cannot_read_is_refused_with_gits_reason`,
  `.claude/skills/shepherd-pull-requests/scripts/test_shepherd_pull_requests.py::AdmissionTest`,
  `skills/repo-cleanup/scripts/test_repo_cleanup_stops.py::StopAndRefusalTests::test_no_planned_action_lets_a_deleting_command_act_without_the_offer_the_apply_wrote`,
  `tests/deployer/test_recovery_migration.py::ReplayedRollbackTests::test_a_replayed_rollback_of_an_adopted_skill_keeps_the_copy_the_first_rollback_restored`,
  `tests/malformed_input/test_faults_folder.py::test_each_command_refuses_a_file_in_a_folder_s_place_and_keeps_it`,
  `skills/ejryan89-code-review-core/scripts/test_review_state.py::ResourceFileLockTests::test_a_file_in_the_lock_s_place_is_refused_at_once_and_kept`
- **Search for:** `"pr", "merge"`, `"--auto"`, `"pr", "edit"`, or `"pr", "close"` with no check of who owns the pull
  request; an `is_<owner>` function that returns `False` from an `except`; a confirmed deletion admitted by what a
  plan planned to offer rather than by the offer it recorded, such as `branch["action"] ==` in an eligibility set; a
  deletion decided by a match with one of two recorded hashes that can be equal, such as `staged_hash` beside
  `backup_hash`, tested before the state that tells the two copies apart; an `OSError` subclass such as
  `NotADirectoryError` or `FileNotFoundError` read as nothing there on a path a later step removes, with no
  `S_ISDIR` or `S_ISREG` check on an `lstat` first, which takes a user's file in a folder's place for a folder left
  behind; a `"switch"` or a `"merge"` that changes a working tree without `"--no-overwrite-ignore"`, since git then
  replaces an ignored file that a check for uncommitted files never names.
- **Examples:** #1686, #1719, #1778, #2209, #3814, #4949

### A lock is one the operating system releases

- **Rule:** Mutual exclusion between processes is held by an operating-system file lock that ends with its holder,
  never by a file or folder whose holder a later process judges gone and then reclaims.
- **Why:** No filesystem step deletes or moves a path only while it still holds what was judged, so two reclaimers
  each take a lock the other made, and two deployments or review writers run at once.
- **Use:** `file_lock:take`, `file_lock:release`, `file_lock:held_elsewhere`
- **Guard:** `tests/deployer/test_rendering_locking.py::LockTests::test_no_deployment_takes_the_lock_while_another_reclaims_a_stale_one`,
  `tests/deployer/test_rendering_locking.py::LockTests::test_a_deployer_from_before_the_file_lock_taking_the_record_after_the_judgment_keeps_it`,
  `skills/ejryan89-code-review-core/scripts/test_review_state.py::ResourceFileLockTests::test_no_session_takes_the_lock_while_another_reclaims_a_stale_one`,
  `skills/ejryan89-skill-core/scripts/test_file_lock.py::FileLockTests`,
  `skills/ejryan89-code-review-core/scripts/test_review_state.py::LockFoldersLeftTests::test_a_lock_not_taken_where_a_release_deletes_nothing_keeps_the_folders_it_made`
- **Search for:** `.mkdir()` or `make_directory` whose `FileExistsError` means another holds a lock; `os.O_EXCL`
  or `open(..., "x")` used as a lock; a `stale` or `reclaim` path that moves, renames, or deletes a lock another
  process may hold; a lock file deleted on Linux or macOS while a waiter may hold it open, with no check that the
  path still names the file locked; a lock file, or the folder a lock file goes in, deleted on Windows, where a
  name another handle holds open stays delete-pending and refuses every open meanwhile; a record a holder from before the file lock may take, removed after it was
  judged stale without first moving it aside and comparing it with what was judged.
- **Examples:** #2658, #2674, #4359

### A decision about merged, retired, or owned is made by identity

- **Rule:** Whether something is merged, retired, or owned is decided by its identity, a commit, never by a name that
  can be reused.
- **Why:** A branch name or a path outlives what it named, so a new branch with an old name is judged merged.
- **Use:** `pull_carried:carried`, `review_insights:decide_custom`, which decides only the custom-candidate rules
  whose IDs the user was shown, `review_records:review_identity`, a review's repository, number, head, base tip, and
  version, so a reader that groups, compares, or relays reviews never takes a later review of one head, as a
  re-review on another base is, for the one before, `github_remote:remote_repository`, the GitHub repository git
  fetches a remote from, so a pull request that decides a branch's deletion is the one its commits went to
- **Guard:** `skills/ejryan89-skill-core/scripts/test_pull_carried.py::CarriedTests`,
  `.claude/skills/shepherd-pull-requests/scripts/test_shepherd_pull_requests.py::MergedTest::test_a_worktree_at_main_that_reuses_a_merged_branch_s_name_is_not_named`,
  `.claude/skills/shepherd-pull-requests/scripts/test_shepherd_pull_requests.py::MergedTest::test_a_worktree_with_its_own_commit_that_reuses_a_merged_branch_s_name_is_not_named`,
  `.claude/skills/shepherd-pull-requests/scripts/test_shepherd_pull_requests.py::MergedTest::test_a_local_branch_that_reuses_a_merged_branch_s_name_is_not_named_for_deletion`,
  `.claude/skills/shepherd-pull-requests/scripts/test_shepherd_pull_requests.py::MergedTest::test_only_an_open_pull_request_of_this_repository_holds_a_merged_worktree_s_line_back`,
  `skills/review-insights/scripts/test_review_insights.py::AnalyzerTests::test_custom_candidates_a_regenerated_report_added_are_refused_and_nothing_is_decided`,
  `tests/validation/one_helper.py::OneHelperPolicies::test_reviews_are_keyed_only_by_their_one_helper_s_identity`,
  `tests/validation/test_one_helper.py::ReviewIdentityTests::test_each_refused_form_fails`,
  `skills/ejryan89-code-review-core/scripts/test_review_specialists.py::PriorJudgeTests::test_a_category_other_reviewers_share_changes_nothing`,
  `tests/validation/one_helper.py::OneHelperPolicies::test_a_remote_s_url_is_read_only_through_its_one_helper`,
  `skills/repo-cleanup/scripts/test_repo_cleanup.py::SweepTests::test_a_pull_request_merged_only_in_the_repository_origin_was_rewritten_from_deletes_nothing`
- **Search for:** a branch, a ref, or a path compared by name, `== branch` or `in branches`, in a decision that a
  pull request is merged, a worktree retired, or a file owned; a `headRefName` read where a `headRefOid` or a commit
  is meant; a name or a head read from another repository's pull request, `isCrossRepository` true, in a decision
  about this repository's own branches; a confirmation checked against a value derived from what was confirmed, such
  as the union of the flags or the count of the items a question named, rather than the items' own IDs, so an item
  added since passes as confirmed; a review keyed, relayed, or retried by its head alone, `["pull_request"]["head_sha"]`
  as a key, "once per head", or a fake change detector's `since_sha == head_sha`, where the same head on another base
  is another review; `"--get-all"`, `"--get"`, or `"get-url"` of a remote's URL outside `github_remote.py`, where the
  configured URL and the one `insteadOf` makes of it can name two repositories; the reviewer that raised a finding read
  from the finding's `category`, which several reviewers may hold and a merge may take from another, where its `source`
  names each.
- **Examples:** #1901, #2238, #2722, #3182, #3244, #4744

### A time option is a positive finite number of seconds

- **Rule:** An option or setting that gives a time limit accepts only a positive finite number of seconds, and refuses
  zero, a negative number, `inf`, and `nan` when it is read.
- **Why:** `float` accepts `inf`, `nan`, and negatives, so a limit can silently become no limit or an immediate
  timeout.
- **Use:** `seconds_option:positive_seconds`, the argparse type every time option takes
- **Guard:** `tests/validation/python_checks.py::PythonChecksPolicies::test_every_time_option_refuses_what_is_no_limit`,
  `tests/validation/test_python_checks.py::test_time_option_policy_refuses_a_float_time_option`,
  `skills/ejryan89-skill-core/scripts/test_seconds_option.py::test_anything_else_is_refused_naming_the_value`
- **Search for:** `rg -n "type=float"` in an `add_argument(` for a `--timeout`, `--wait`, or other seconds option;
  `type=int` on such an option; `timeout=` given a value read from an argument or a file with no check that it is
  above zero and finite.
- **Examples:** #1756, #1837, #1883, #1899

### A deadline holds every step its promise names

- **Rule:** A deadline a document promises holds every step the promise names, each process a step starts given no
  more than the time left, never only the steps that check the clock themselves.
- **Why:** A step that keeps its own fixed timeout, or that runs between two looks at the clock, can outlast the
  deadline by as much as the input asks of it, and the promise past it, such as the hook's own timeout, is broken
  unseen.
- **Guard:** one test for each step a deadline holds, each failing with that step's bound removed:
  `tests/deployer/test_verify.py::ConverseTests::test_a_program_whose_kill_is_never_reported_ends_in_a_listing_error_within_the_waits_bounds`,
  `tests/deployer/test_verify.py::ConverseTests::test_a_line_already_queued_when_the_deadline_passes_is_not_read`,
  `skills/ejryan89-skill-core/scripts/test_bounded_process.py::StreamingTests::test_closing_kills_a_command_that_never_reads_while_another_thread_is_blocked_writing`,
  `skills/audit-ai-config/scripts/test_mcp_handshake.py::test_a_request_the_server_never_reads_fails_within_the_timeout_and_the_server_is_stopped`,
  and `skills/update-coding-agent-skills/scripts/test_remote_refs.py::test_the_git_directory_lookup_after_an_answered_failure_keeps_the_callers_time_limit`
  with `skills/update-coding-agent-skills/scripts/test_remote_refs.py::test_a_failure_git_did_not_answer_makes_no_further_git_call`,
  which hold the lookup made while a failure is classified to the caller's limit, and to the failures it can change;
  and, for a workflow job whose later steps run after a failure, such as a run record's upload,
  `tests/validation/test_workflows.py::test_a_job_with_a_step_run_after_a_failure_bounds_every_step_within_its_own_limit`,
  which holds every step to a limit of its own, the limits together inside the job's
- **Search for:** `deadline` or `time_left` in a module whose functions start a process with a fixed `timeout=` while a
  caller holds a deadline; a loop that looks at the clock once per item while
  each item's work starts processes; a deadline set after work it promises to bound has begun; a loop that gathers
  what it finds into a local and returns it only at the end, while a step inside it can raise the deadline's error;
  a handler that counts the deadline's own error as cut short but not a process's timeout error, which a step given
  the time left raises when the deadline ends inside it; a test that moves the clock only between steps, never
  inside one; a `.kill()` followed by a `.wait()` with no `timeout=`, which waits for as long as the kill goes
  unreported; a write to, flush of, or close of a child's stdin outside the limit its reads keep, since a child that
  stops reading holds a blocking write, and a buffered pipe's close waits for a write another thread has under way;
  a lookup made while a failure is classified, such as `common_git_directory` in an `except GitError` handler, given
  no `timeout=` while the failed call had one, or run for a failure whose class it cannot change, such as a timeout.
- **Examples:** #2031, #2087, #2092, #2132, #2184, #2462, #2853

### A list of any length reaches a program on its standard input

- **Rule:** A program is given a list whose length its caller does not set, such as the files a checkout changed, on
  its standard input where it reads one, and otherwise in calls measured by their characters, never by how many
  entries each holds.
- **Why:** Windows starts no command line over 32,767 characters, so a fixed number of entries passes every test on
  short paths and starts nothing in a checkout whose folders are deep.
- **Use:** `git_client:path_lines`, the standard input of a git command that reads its paths there;
  `run_dotnet_format:batches`, for a program that reads its files from its arguments alone.
- **Guard:** `skills/ejryan89-skill-core/scripts/test_working_tree_changes.py::BatchTests::test_however_many_and_long_the_paths_no_command_outgrows_a_command_line_and_each_is_hashed_once_in_order`,
  `skills/repo-cleanup/scripts/test_repo_cleanup_held_state.py::HeldStateTests::test_however_many_and_long_the_marked_paths_no_command_outgrows_a_command_line_and_each_edit_is_named`,
  `skills/dotnet-format/scripts/test_run_dotnet_format.py::BatchTests`
- **Search for:** a slice by a fixed count, such as `[start : start + `, whose entries follow `"--"` in a command; a
  starred list of paths in a command's arguments, `*(record.path for`, `*paths`, or `*files`, checked for what bounds
  its characters (a list the repository writes out itself, such as a constant of options, is innocent).
- **Examples:** #4811

### Work that grows toward a fixed limit is measured against it

- **Rule:** Work that grows with the repository and runs under a fixed limit has its largest unit recorded and refused
  while it still fits, and no one unit takes on every item a folder gains.
- **Why:** The limit is met on the slowest machine first, so the failure lands on whichever change runs next, whatever
  it touches, and reads as that change's fault or as chance.
- **Use:** `tests.validation.job_selection:shard_time_problems`
- **Guard:** `tests/validation/job_selection.py::JobSelectionPolicies::test_no_suite_s_slowest_shard_nears_the_time_limit`,
  `tests/validation/suite_discovery.py::SuiteDiscoveryPolicies::test_each_recorded_test_runs_on_a_shard_of_its_own`
- **Search for:** a `MAXIMUM_` or `MAX_` constant that caps how far work is split, checked for what watches each part's
  size once the cap is reached; a `for` loop over every scenario, fixture, or tracked file inside one test, where
  `pytest.mark.parametrize` would let the suite's shards share its cases; one run of every scenario on every model where
  one scenario of each kind proves the same thing; a `setUp` that loads every item of a folder to pick a few, which each
  test of its class then repeats; a total, such as a suite's summed seconds, read where the limit holds
  the largest part.
- **Examples:** #4625

### A test's time-out is injected, never raced

- **Rule:** A test that expects a step to run out of time makes it run out, by a stub that raises the time-out or a
  clock the test moves, and a test of anything else reads with a clock that moves only when the test moves it and
  hands each real process it starts a limit of the test's own, through the same seam as the code's real limit.
- **Why:** A real process given a limit it can beat, or a real clock a loaded runner can run out, decides the result
  by the runner's speed, so the test fails at random on a change that touches nothing it reads.
- **No guard:** The suites that held this rule by a test of their own clock left with the hub guard they tested.
  Whether a test races a real limit is a judgment reading the test settles, so review of each test that expects a
  time-out holds the rule.
- **Search for:** a stub that hands a real git or other process a timeout under a second and expects it to expire,
  such as `READING_SECONDS - 0.0005`; `time.monotonic() - started` asserted below a bound when the process timed
  can finish on its own, rather than one that sleeps far past the bound to show it was stopped; a test of a reason
  other than the time-out that reads a command through a real clock while it starts pwsh, bash, or git; a test that
  holds the clock still but lets the code hand a real process what is left of its time, as the guard handed pwsh
  what was left of its reading time.
- **Examples:** #2256, #2355

### A check reaches its whole rule

- **Rule:** A policy, an audit brief, or a gate reaches every place its rule covers, in every language the fact is
  written in and through every indirection that carries it, never a narrower set its author swept by area. Where the
  indirection is a language's open set of spellings, as Python's ways of reaching a name by a value are, the first
  remedy is to restrict the language: refuse the indirect forms at the source, so the check reads only direct ones,
  rather than widen its reader to the next spelling an issue names.
- **Why:** A rule held only where a sweep reached keeps failing in the places it missed, and passes them as checked,
  and a reader widened one spelling at a time never reaches the end of an open set.
- **Use:** `tests.validation.python_checks:indirection_problems`, `tests.validation.python_checks:owner_only_problems`,
  and `tests.validation.python_checks:policed_call_problems`, which refuse dynamic name lookup, an owner-only callable
  referenced outside its owners, and an argument a policed call takes that its readers cannot follow, over the one
  catalogue of lookups by name, `tests.validation.validation_support:NAME_LOOKUPS`;
  `tests.validation.validation_support:scope_problems`, which holds a policy's scope, named as data, to every
  non-test module ruff checks, each part it leaves out stated with its reason, as
  `tests.validation.python_checks:claim_omissions` and `tests.validation.duplication:duplication_omissions` state them;
  `powershell_startup:startup_command`, the one reading of PowerShell's start-up parameters, through which the
  commands policy reads the script pwsh or Windows PowerShell is started to run as it reads a shell's -c script;
  `exit_calls:call_code`, the one reading of the code an exit call exits with as Python reads its arguments, which the
  exit tables, the script-results policy, and audit-skill's inventory all read;
  `tests.validation.skill_scripts:parser_names`, the one reader of a module's argument-parser bindings, which the
  script-results policy and the exit tables both read; and
  `tests.validation.validation_support:relative_import_aliases`, the one reader of what a relative import binds.
- **Guard:** `tests/validation/python_checks.py::PythonChecksPolicies::test_no_name_is_looked_up_dynamically`,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_owner_only_names_are_referenced_only_by_their_owners`,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_policed_calls_take_literal_arguments`,
  `tests/validation/test_python_checks.py::test_each_spelling_the_resolver_did_not_follow_is_refused_at_the_source`,
  `tests/validation/test_shell_readers.py::test_the_command_policy_reads_the_script_a_powershell_start_up_runs`,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_claim_policies_read_every_module_their_rules_speak_of`,
  `tests/validation/duplication.py::DuplicationPolicies::test_the_duplication_policy_reads_every_module_its_rule_speaks_of`,
  `tests/validation/test_python_checks.py::test_a_policy_scope_fails_for_each_module_it_skips_and_each_stale_omission`,
  `tests/validation/test_skill_layout.py::SkillLayoutFixtures::test_an_install_path_is_refused_under_every_spelling_of_the_home`,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_every_process_starts_without_git_repository_variables`,
  `tests/tools/test_mutation_gate.py::test_a_mutant_on_a_continuation_line_runs_against_the_suite_that_executed_its_statement`,
  `.claude/skills/audit-repository/scripts/test_audit_repository.py::ReleaseTests::test_every_brief_carries_the_kinds_of_drift_and_the_report_template`,
  `.claude/skills/audit-repository/scripts/test_audit_repository.py::TrainTests::test_a_train_s_fix_is_listed_with_its_own_diff_after_the_fixes_before_it`,
  `.claude/skills/review-repository/scripts/test_review_repository.py::ManifestTests::test_every_file_the_design_trust_model_names_reaches_the_trust_boundary_reviewer`,
  `skills/ejryan89-skill-core/scripts/test_runtime_support.py::test_a_python_git_call_names_its_subcommand`,
  `skills/ejryan89-skill-core/scripts/test_exit_calls.py::ExitCallTests::test_a_call_python_refuses_for_its_arguments_exits_1_and_any_other_reads_its_code_argument`,
  `tests/validation/test_skill_scripts.py::test_script_contract_policy_reads_each_report_through_the_module_s_names`
- **Search for:** a reader that records a placeholder for a value it cannot read and then drops it by the word's
  truth, as `if subcommand := ...` drops an empty one; a policy fix that adds one more spelling of a lookup, a binding, or an unpacking to a reader, where
  an indirection policy could refuse the construct instead; a `*_ALLOWED` entry in `INDIRECTION_ALLOWED`,
  `OWNER_ONLY_ALLOWED`, or `POLICED_CALL_ALLOWED` whose site a direct form could replace;
  a review route whose `include` patterns name files by hand where a document owns the list, such as
  the boundaries of the trust model in `docs/design.md`, and a row of that list naming only a suite or a document, not
  the code that holds it; a policy whose file list is a hand-kept tuple of directories, such as a `*_ROOTS`, that no
  `scope_problems` test holds, or a `glob(`
  narrower than the rule's statement in `CLAUDE.md` or `docs/`; `rg -n "glob\(\"\*\.sh\"\)|suffix == \"\.sh\"" tests/validation/`,
  a policy that reads one shell, or a shell's `-c` script but not PowerShell's `-Command`; a fixture suite whose violating inputs cover one of the forms the rule names; a
  policy that refuses a sentence as an exact substring, which a capital, a reflowed line, or an optional word walks
  past; an audit brief that asks only for drift; a `scope_problems` call whose modules are filtered by the roots it
  is held to, which compares a list with itself; a second reader of a fact another module already reads, such as a
  module's own reader of relative imports, parser bindings, or exit calls beside the shared one, which drift apart;
  a `continue-on-error`, or another way to go on after an error, checked at a job but not at its steps; a reader of
  an exit call's code that takes a keyword the call refuses; a reader of `main`'s history that takes each commit for
  one pull request by its squash title, where a merge train's commit lands several.
- **Examples:** #1366, #1598, #1678, #1722, #2260, #2352, #1884, which adds the check that holds a policy's scope
  to its rule, #2315, whose resolver spellings the indirection policies refuse at the source, #2388, #2730, #2699, and
  #4516

### A check pins the form it accepts when the forms it refuses are open

- **Rule:** Where the ways to break a rule are an open set, such as a shell's flags that switch errexit off, the
  wordings a program prints for a local fault, or the spellings that disable a workflow step, a check states the one
  form it accepts, or the structure every violation shares, and refuses everything else, never a list of the
  violating spellings found so far.
- **Why:** A list of refused spellings passes the next spelling as checked, and each review round finds one more, so
  the fix never converges; a pinned form or a structural test refuses spellings nobody has named yet.
- **Use:** `tests.validation.workflows:deployable_bash_problems`, which pins each deployable job's Bash check to its
  own step in one exact form instead of refusing set +e and its variants; `git_client:local_failure`, which reads a fault that names
  a path inside the local git directory or reports a failed write by its structure rather than by its wording,
  keeping a short marker list only for the faults git reports with no path; `file_presence:_pattern_parts`, which
  accepts a glob pattern only when Windows path rules read in it exactly the parts a forward slash separates and
  each part is one name in its folder, with `file_presence:_is_one_name`, rather than refusing a list of absolute
  spellings; `tests.validation.python_checks:presence_problems`, which refuses every presence predicate outside
  file_presence however its answer is used, rather than the spellings of its False found so far, and follows a
  file_presence test's answer through its bindings and comparisons to each refusal it reaches.
- **Guard:**
  `tests/validation/test_workflows.py::DeployableBashFixtures::test_each_job_checks_its_bash_in_one_exact_step_and_the_macos_job_installs_homebrews`,
  `skills/ejryan89-skill-core/scripts/test_file_presence.py::MatchingTests::test_a_pattern_one_platform_reads_as_more_than_names_below_the_folder_is_refused_on_every_platform`,
  `skills/ejryan89-skill-core/scripts/test_git_client.py::test_a_fetch_that_failed_in_the_local_repository_is_not_the_remote_s_failure`,
  `skills/ejryan89-skill-core/scripts/test_git_client.py::test_a_fetch_whose_failure_names_nothing_local_is_the_remote_s_failure`,
  `skills/ejryan89-skill-core/scripts/test_git_client.py::test_only_a_timeout_among_the_failures_git_never_answered_is_the_remote_s`,
  `tests/validation/test_python_checks.py::test_presence_policy_refuses_each_empty_answer_form`,
  `tests/validation/test_workflows.py::DeployablePathFixtures::test_a_job_that_changes_path_after_its_verify_step_fails`
- **Search for:** a regular expression of alternatives that refuses spellings of one effect, such as
  `re.compile(r"set\s+(?:\+e|`, which the next combined flag walks past; a tuple of message substrings named
  `*_MARKERS` or `*_SPELLINGS` that decides a classification; a fix commit whose diff only adds one more alternative
  or one more marker after a review finding; a policy that refuses a workflow step's bad forms instead of requiring
  its one good form; a check that runs once and trusts every later step not to undo it; a relative path or pattern
  check that refuses parts such as `""`, `.`, `..`, or a leading `/` one by one, which a drive or a backslash walks
  past.
- **Examples:** #2751, where four review rounds each found one more local-failure wording until the classifier read
  git's write-error line by its shape; #2759, where refusing errexit spellings gave way to pinning the check step's
  exact form; #2468, whose hub guard was rebuilt as an allow-list after three outside passes in a row found leaks;
  #2733, where `file_presence.matching` refused empty, `.`, and `..` parts and matched nothing for a drive pattern;
  #2285, where each review of the presence policy found one more spelling of a predicate's False until the policy
  refused every presence predicate outside file_presence; #2811, where widening the hub guard's catalogue of writing
  programs found the next writers at once, until every program it does not know to write nothing was judged by its
  words; #2760, where the deployable jobs' tool checks trusted every later step to keep the PATH they checked until
  validation refused any later step that names PATH or writes the files a step hands the next its environment through.

### A check reads its subject through its consumer's reader

- **Rule:** A check reads what it holds through the reader or builder its consumer uses, never a re-derivation of the
  same fact.
- **Why:** A check that derives the set itself agrees with its own copy and passes what the consumer reads otherwise.
- **Use:** `deployer.render:shipped_files`, `suite_names:is_suite_name`,
  `runtime_support:carried_needs`, `runtime_support:python_git_subcommands`, `forms_considered:forms_fault`
- **Guard:** `tests/validation/test_suite_discovery.py::test_a_parametrized_test_is_never_recorded_since_the_sharded_run_collects_only_its_cases`
- **Search for:** `rglob("*")` in `tests/validation/` where `shipped_files` is meant; a `["claude"`, `["codex"`, or
  `["copilot"` command line in `tools/` built outside the function real runs use; a policy that reads test names from
  source where the runner collects cases.
- **Examples:** #1368, #1508, #1853, #1859

### A statement about another program cites its current source

- **Rule:** A statement about another program cites that program's current source, and its command lines and the
  changelog entries that touch a term the code uses are exercised or read against its latest release on a schedule.
- **Why:** A release that drops a flag or changes a behavior otherwise breaks every run, or leaves a document wrong,
  until someone happens to probe it.
- **Use:** `check_provenance:load`, `guidance_record:canonical_url`, and `tools.runtime_changelogs:watch`, which
  the Runtime Changelogs workflow runs weekly as an advisory watch that refuses nothing: it lists the
  changelog entries and moved guidance pages for a reader to act on; and
  `tests.validation.skill_layout:runtime_statement_source_problems`, which holds each sentence of a runtime's support
  page or the installation guide that states how a runtime behaves to a link, in its paragraph, to a page or changelog the guidance record
  lists, so the guidance audit and the watch reread it, or to a reason in `tests.validation.skill_layout:UNSOURCED_STATEMENTS`.
- **Guard:** `.github/workflows/runtime-command-lines.yml`,
  `tests/validation/skill_layout.py::SkillLayoutPolicies::test_runtime_pages_link_a_source_the_guidance_record_rereads_for_each_runtime_statement`,
  `tests/validation/test_skill_layout.py::test_a_runtime_statement_with_no_link_in_its_block_fails_and_one_beside_a_recorded_page_passes`,
  `tests/tools/test_runtime_command_lines.py::CapturedTests::test_each_runtimes_real_refusal_of_a_flag_is_read_as_one`,
  `tests/tools/test_captured_samples.py::test_a_sample_older_than_its_runtimes_version_is_behind_and_one_at_it_is_not`
- **Search for:** a sentence about a runtime's behavior in a table row or one that starts with the deployer, which
  the policy does not read, with no link; one in `docs/*-support.md` or `docs/installation.md` whose verb the policy does not read after the runtime's name, as in
  `Codex CLI before 0.88.0 does not say`; `always`, `never`, `only`, `cannot`, or `does not` in a support page; a `"--` flag literal in a list passed to
  `copilot`, `codex`, or `claude` that `tools/runtime_command_lines.py` does not build; a `"decision"` entry in a
  skill's `references/provenance.json` that states what a runtime does, where no `"page"` entry of the same check
  states it; `does not list` or `not list yet` beside a page in a provenance passage, a policy, or a comment.
- **Examples:** #1362, #1409, #1538, #1573, #1581, #1583, #1842, #1856, #2571, #2576, #2580

### A fix reaches every sibling of its construct

- **Rule:** A defect's fix starts by searching for the same construct elsewhere, the other callers of the same reader
  or writer, and its twin in the other shell or runtime, fixes each sibling whose fix is mechanical, and files one
  whose fix changes a design or needs a larger rework.
- **Why:** A fix that reaches only the reported instance leaves the rest to be found again; the twin sweep before each
  tag searches every fix since the last one again, for the twins its own search missed.
- **Guard:** `.claude/skills/implement-change/SKILL.md#3-bug-class`,
  `.claude/skills/audit-repository/SKILL.md#4-confirm-before-filing`, the fix body's Forms considered section,
  `tests/validation/pull_request_body.py::PullRequestBodyPolicies::test_a_fix_body_fills_its_forms_considered_section`,
  and the fix reviewer given the closing issue,
  `.claude/skills/review-repository/scripts/test_review_repository.py::SiblingSpellingsTests`
- **Search for:** the name of the function, call, or literal the fix changed, across `skills/`, `deployer/`, `tools/`,
  and `.claude/skills/`; its Bash twin in `*.sh` and its PowerShell twin in `*.ps1`; the **Search for** of the
  pattern above that the defect is an instance of.
- **Examples:** #1369, #1521, #2184, #2248, #2297

### A foreign function declares its types

- **Rule:** Every foreign function is declared, once, in `ctypes_bindings.py`, with its `argtypes`, its `restype`, and
  the convention its error is read by, and read elsewhere only through the record it returns; every structure is laid
  out there, in a factory built at both pointer widths.
- **Why:** An undeclared function passes and returns a C `int`, which truncates a handle on a 64-bit process, and a
  structure checked at one width can be a word short at the other.
- **Use:** `ctypes_bindings:kernel32`, `ctypes_bindings:last_error`, `ctypes_bindings:failure`,
  `ctypes_bindings:returned_failure`, `ctypes_bindings:process_id_list`
- **Guard:** `tests/validation/python_checks.py::PythonChecksPolicies::test_every_ctypes_foreign_function_called_is_declared`,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_owner_only_names_are_referenced_only_by_their_owners`,
  `tests/validation/test_python_checks.py::test_ctypes_policy_refuses_a_library_a_base_class_binds_in_another_module`,
  `tests/validation/test_python_checks.py::test_ctypes_policy_refuses_a_foreign_function_referenced_undeclared`,
  `tests/validation/test_python_checks.py::test_owner_only_policy_refuses_each_reference_outside_its_owners`,
  `tests/validation/test_python_checks.py::CtypesCatalogueFixtures`,
  `skills/ejryan89-skill-core/scripts/test_ctypes_bindings.py::LayoutTests`,
  `skills/ejryan89-skill-core/scripts/test_ctypes_bindings.py::DeclarationTests`
- **Search for:** `ctypes.windll.` or `WinDLL(` in a module, with a function of it called and no `.argtypes =` or
  `.restype =` for that function; a field of a `ctypes_bindings` record with no declaration in `kernel32()`; a
  `self.` or `cls.` read in a class whose base is imported from a module that binds a library, which the policy reads
  in its own module only unless the base is followed; `type(` or `.__class__` of a ctypes value, or `__mul__` or
  `operator.mul` given a ctypes type, outside `ctypes_bindings.py`.
- **Examples:** #1363, #1600, #2369

### A pipe's reader never ends before its writer under `pipefail`

- **Rule:** A Bash suite that sets `pipefail` reads text it matches from a here-string, and a first line by parameter
  expansion, never through a pipe into a reader that exits early: `grep -q`, `-m`, `-l`, or `-L`, `rg -q`, `-m`, or
  `-l`, `head`, an `awk` program whose `exit` stands outside `END`, or a `sed` script with `q` or `Q`.
- **Why:** `grep -q` exits at its match, `head` at its count, and `awk` at its `exit`, the writer then fails with
  `SIGPIPE`, and `pipefail` makes that an intermittent failure.
- **Guard:** `tests/validation/suite_discovery.py::SuiteDiscoveryPolicies::test_no_bash_suite_pipes_into_a_reader_that_ends_early`
- **Search for:** `| grep -q`, `| grep -m`, `| grep -l`, `| grep -L`, `| rg -q`, `| awk` with `exit`,
  `| sed` with `q` or `Q`, or `| head` in any form, `-n`, `-c`, `-1`, or alone, in a `.sh` file that turns `pipefail`
  on by `set`, `shopt -so`, `builtin set`, `bash -o pipefail`, or `SHELLOPTS`; the reader also in a `{ ...; }` or `( ... )` group or an `if`, `while`, `until`, `for`, `select`, or
  `case` after the pipe, in a function the pipe runs, in a `bash -c` or `eval` script, in a `$(...)` or backtick
  substitution, whether the pipe stands inside it or feeds the command, function, or `bash -c` or `eval` script that
  holds it, as in `seq 9 | echo $(head -n 1)` or `f() { echo $(head -n 1); }; seq 9 | f`, by a path such as `/usr/bin/head`, or behind `env` (and `env -S`), `exec`, `timeout`, `command`, or `sudo`, each by a
  path or not, and `head` whose last count is positive, as in `head -n -1 -n 1`.
- **Examples:** #1557, #1602, #2151, #2417, #4784

### A program whose status is the verdict starts with no shell above it

- **Rule:** A check whose verdict is a program's exit status starts that program as its own process, judged by the
  runner, never as one link of a shell's command chain or loop.
- **Why:** On Windows, an MSYS Bash reads a child that Windows ends as exit 0, so `set -e` and `&&` go on and the
  ended check passes; only the last command's low byte reaches the runner.
- **Use:** `tests.validation.shell_targets:run_bash_suite`, `tests.validation.job_pool:run_process`, which names a
  termination as one.
- **Guard:** `tests/validation/test_shell_targets.py::ProgramEndingFixtures`
- **Search for:** `" && ".join(` building a command line a shell runs; `"-c"` beside `find_git_bash()` or
  `find_bash()` whose script starts several programs and whose one status is read as their verdict; a `( ... )`
  subshell's `$?` in a Bash loop read as a child's verdict.
- **Examples:** #654, #1355, #1798, #1963

### A file handed to another process appears whole

- **Rule:** A file one process writes for another is written to a temporary name beside it and renamed into place,
  and its reader marks the read `replaced`.
- **Why:** A reader that runs before its writer finishes reads an empty or partial file, and on Windows a read that
  meets the rename may find the name absent for a moment.
- **Use:** `atomic_file:replace_text`, `atomic_file:replace_bytes`, `json_reader:read_file`, `atomic_file:while_refused`,
  `atomic_file:read_refusals`, `atomic_file:present_when_replaced`, and `deployer.manifest:load`, marked replaced by
  `deployer.check:execute` and `deployer.verify:execute`, and by the dry run of `deployer.pipeline:execute`, which
  hold no deployment lock; `memory_audit:manifest_skill_files`, which
  reads the deployed manifest without the lock; and `tree_reader:TreeReader.present` and
  `tree_reader:TreeReader.contents`, marked replaced, for a file a tree-bound reader reads while another process
  replaces it, as `memory_audit:read_index` reads MEMORY.md, which another session's reindex replaces; and
  `file_presence:own_entry`, which answers in one look whether anything is at a path and what it is
- **No guard:** Whether a reader can run before its writer finishes depends on the processes' timing, which reading
  the code cannot settle. The canary's own case is held by
  `tests/tools/test_runtime_canary.py::test_an_empty_pid_file_is_a_named_wait_rather_than_a_parse_error`, the
  deployer's manifest read by `tests/deployer/test_state_files.py::ReplacedManifestTests`, curate-agent-memory's by
  `skills/curate-agent-memory/scripts/test_memory_audit.py::ReplacedManifestTests`, its index's by
  `ReplacedIndexTests` there, the tree-bound reads by
  `skills/ejryan89-skill-core/scripts/test_tree_reader.py::ReplacedReadTests`, and review holds the rest.
- **Search for:** `.write_text(` or `open(` with `"w"` on a pid, lock, status, or record file another process polls;
  a reader that loops until `.exists()` and then reads at once; a replace tried once, such as `temporary.replace(`
  outside `atomic_file`'s waits; a check of whether a file another process replaces is there, made without
  `present_when_replaced`, whose answer of nothing is then read as no file; and a stat of a path after an
  `is_occupied` of it, which raises for a name gone between the two looks.
- **Examples:** #1354, #3189, #3477, #3582, #4043

### A command stopped between two writes can be run again

- **Rule:** A command that makes more than one lasting write leaves, wherever its process ends, a state its next run
  finishes or replaces, and it records each finished item of its work as the item finishes, never once after them all.
  A handler that undoes an earlier write asks the disk whether the later one took place, never the error it caught.
- **Why:** A process that is killed runs no `except` and no `finally`, so a clean-up there covers a failed write and not
  a stopped one. An archive that wrote a report and then its record refused every later review of a pull request over a
  report whose record was never written, and a run list saved after its loop named as failed a review already archived.
  Saving the list sooner left the same failure between the record and the list, until the next run judged the archived
  review by its content. Python raises an interrupt that arrives during a rename once the rename is done, so a handler
  that took the error for a failed write deleted the report of a record already archived, and the folder of a run
  already listed.
- **Use:** `review_archive:commit_record`, which replaces, under the archive's lock, a report that has no record, and
  `review_pipeline:finalize`, which tells its caller of a review as soon as it is archived, and
  `review_operation:commit_adapter_result`, which knows a review it already archived by its content, and
  `review_records:write_record_pair`, which takes a report back only while no record is in place.
- **Guard:** `skills/ejryan89-code-review-core/scripts/test_review_archive.py::ArchiveTests::test_a_review_killed_between_its_report_and_its_record_leaves_the_next_one_recorded`
  and `skills/ejryan89-code-review-core/scripts/test_review_pipeline.py::UnfinalizedTests::test_a_finalize_killed_once_it_archived_a_review_is_finished_by_the_next_one`,
  which end a child process at each such point, and
  `skills/ejryan89-code-review-core/scripts/test_review_pipeline.py::UnfinalizedTests::test_a_finalize_interrupted_as_a_record_is_published_is_finished_by_the_next_one`,
  which raises the interrupt once the record is in place
- **Search for:** an `unlink(` in an `except BaseException` that undoes an earlier write; two `atomic_write_text(`,
  `atomic_write_json(`, or `replace_text(` calls in a row, where the next run refuses either name as taken or compares
  one file with the other; a save of a list or a state after a `for` loop whose steps each change something for good.
- **Examples:** #4860, #4873, #4922

### Two runs that save one record lose neither's change

- **Rule:** A command that changes a record holds one lock from its read of the record to its write, and where the
  record already holds another run's value for the same key, the order of the writes never lets the less complete value
  replace the more complete one.
- **Why:** Two runs that each load a record, act, and save the whole of it both report success, and the last save drops
  the other's change. A lock taken only for the write puts the two saves in order and loses the change all the same.
- **Use:** `github_activity_report:_record`, which reads the history again under its lock and never lets a partial count
  replace a finished one saved since the run began
- **Guard:** `skills/github-activity-report/scripts/test_github_activity_report.py::test_a_month_another_run_finished_meanwhile_is_not_made_partial_again`,
  `skills/github-activity-report/scripts/test_github_activity_report.py::test_two_runs_that_write_one_history_at_once_both_keep_their_rows`,
  `tests/tools/test_outside_review_runs.py::RecordTests::test_a_run_recorded_while_another_is_being_written_is_refused_and_neither_is_lost`
- **Search for:** a record loaded before a lock is taken, or with none, and saved whole later, as a `read_` of a file
  and a `write_` of the same file in one command with a question, a search, or a git call between them; a merge of two
  versions of a record in which the incoming one always wins, such as `{**held, **mine}`, where one value can be more
  complete than the other; two files that must agree, each replaced under a lock of its own.
- **Examples:** #4925, #4926, #4956, #4964

### A deletion stopped partway is told from a change

- **Rule:** A copy whose content a later step judges, such as by a recorded hash, is renamed to a name only its deleter
  uses before it is deleted, and the step that meets that name finishes the deletion. It goes to that name only once
  it is judged again under another name only its deleter uses, where nothing that finds it by its path can write.
- **Why:** A deletion a kill or an error stops partway leaves a remainder that matches nothing, which a recovery that
  reads it where the copy stood takes for someone's change and keeps or refuses.
- **Use:** `deployer.journal:_delete_checked` and `deployer.journal:_delete_backup`, which rename the copy to
  `deployer.names:checking_name` and judge it again there, `deployer.journal:_to_deletion_name`, which journals the
  second look's record of each file and then renames a copy proven the run's to `deployer.names:deletion_name`, or to
  `deployer.names:spare_deletion_name` while a leftover stays there, `deployer.journal:_delete_recorded`, which deletes
  it file by file against that record and keeps what changed after the look, and `deployer.journal:_finish_deletion`,
  which finishes what a stopped deletion left under either name and only names what it cannot delete, so a leftover
  fails no later run.
- **Guard:** `tests/deployer/test_backup_settlement.py::SettlementTests::test_finalization_and_recovery_settle_each_backup_alike`,
  whose rows include a deletion killed partway and one failing partway, and
  `tests/deployer/test_recovery_migration.py::RecoveryTests::test_a_rollback_killed_partway_through_deleting_the_installed_copy_is_finished_by_the_next`,
  and, for a leftover that cannot be deleted, `tests/deployer/test_recovery_migration.py::RecoveryFailureTests::test_a_leftover_with_no_record_at_the_deletion_name_fails_no_later_rollback_or_finalization`
  and the tests of a deletion stopped partway beside one, such as
  `tests/deployer/test_recovery_migration.py::RecoveryFailureTests::test_a_rollback_killed_partway_through_its_deletion_beside_a_held_leftover_is_finished_by_the_next`,
  and, for a copy written into before its rename, `tests/deployer/test_recovery_migration.py::CheckedRemovalTests`,
  and, for a file written or added after the second look, `tests/deployer/test_deletion_record.py::DeletionRecordTests`
- **Search for:** `fsops.remove(` or `shutil.rmtree(` of a path a later step reads with `hash_path(`, `_hash_existing(`,
  or `backup_unchanged(`; a retry that compares a tree it may have been deleting when it stopped; a deletion name
  given a copy before the copy is proven the run's.
- **Examples:** #2314, #2449, #4028

### A missing record decides nothing it would have decided

- **Rule:** A decision a record makes, such as whether a run was committed, is never taken from the default a loader
  gives a missing record while evidence written after the record remains, and the writer writes the record before
  that evidence, so a missing record beside it can only mean the record was moved or lost.
- **Why:** A missing record read as its default answers in its place, as a manifest moved aside once read as "no run
  committed" and rolled back a run it had committed, and an archive on a disk that was not mounted once read as no
  reviews and wrote a report again without the decisions recorded in it.
- **Use:** `deployer.manifest:save_if_missing`, which `deployer.journal:prepare_roots` runs before a run's journal;
  `deployer.journal:check_manifest_beside_runs`, which refuses a journal beside no manifest before recovery; and
  `deployer.journal:_committed_run_id`, which answers None, undecided, for a missing manifest; and
  `review_insights:refuse_absent_archive`, which a report made from an archive runs before it is written again.
- **Guard:** `tests/deployer/test_state_files.py::StateFileTests::test_a_dry_run_refuses_each_state_the_deployment_refuses_before_recovery_pending_run_or_not`,
  whose "manifest missing beside a pending run" row holds the deployment and the dry run to one refusal,
  `tests/deployer/test_recovery_migration.py::ManifestStateTests`,
  `skills/review-insights/scripts/test_review_insights.py::KeptDecisionTests`, and, for a code-review run list,
  `skills/ejryan89-code-review-core/scripts/test_review_pipeline_main.py::PrepareTests::test_a_call_stopped_while_preparing_leaves_its_group_pending_and_each_recorded_run_listed`
- **Search for:** `manifest.load(` or another loader that returns a default for a missing file, read to decide
  something a journal, a lock, or a staging folder written after that file still depends on; `.get("last_run_id", "")`
  read where the file may be missing; a file that holds what a user recorded, written again from sources whose reader
  answers an empty list for a missing folder; a list of work saved with items taken out of it, such as
  `runs["pending"] = rest` before `atomic_write_json(path, runs)`, ahead of the write that records what became of them,
  so a run stopped between the two leaves items no record holds and a reader of the list answers that all is done.
- **Examples:** #2312, #3381, #4769

### A link to nothing is missing to a reader and taken to a writer

- **Rule:** A reader answers a symbolic link whose target does not exist as the path missing, never as something of
  another kind, and a writer that read a path as missing never follows the link to create the file it leads to: it asks
  whether anything occupies the path, writes through a call that replaces the link itself, or, for a file the user
  keeps, refuses, naming the link.
- **Why:** Nothing can be read through such a link, so "not a file" sends a user looking for something that was never
  there; a write that follows it creates a file wherever the link points, outside the folder the writer owns; and a
  write in the place of a link the user made, to a disk that is not mounted, say, leaves the file it led to with nothing
  leading to it, as a second flag store that starts again at the first ID did.
- **Use:** `file_presence:is_present`, `file_presence:is_directory`, `file_presence:is_there`, and
  `file_presence:refusal_reason`, which answer a link to nothing as missing; `file_presence:is_occupied`, the writer's
  question, which counts it as occupying its place and which no reader asks; `file_presence:link_to_nothing_on`,
  which a writer asks of a path as given before it resolves it; `atomic_file:replaced_file`, which refuses one where a
  file the user keeps is written; `atomic_file:replace_bytes`, which replaces the link itself;
  `atomic_file:replace_tracked`, the one write of a file a checkout tracks by the repository's tools and scripts, which
  also refuses, through `atomic_file:refuse_linked_folders`, a link at a folder on the way that would put the file
  wherever it leads; and `atomic_file:create_exclusive`, the one exclusive create of a new file, which looks for any entry
  first and checks after that the file it made is the path's own, since Windows' exclusive create follows a link to
  nothing and creates the file it leads to (golang/go#73702).
- **Guard:** `tests/malformed_input/test_faults_link.py::test_each_command_reads_a_link_to_nothing_as_the_file_missing_and_never_writes_through_it`,
  which places a link to nothing at each file every driven command reads and fails a run that names it as another
  kind, refuses it otherwise than a missing file, creates the file it leads to, or, at an input its
  driver hands to a writer, does anything but refuse it,
  `skills/ejryan89-skill-core/scripts/test_atomic_file.py::ReplacedFileTests::test_a_link_to_nothing_is_refused_naming_the_link_with_the_link_kept_and_nothing_made`,
  `skills/ejryan89-skill-core/scripts/test_file_presence.py::FilePresenceTests::test_a_link_to_nothing_reads_as_missing_and_occupies_its_place`,
  `tests/deployer/test_presence_reads.py::DeployerPresenceTests::test_a_link_to_nothing_reads_as_missing_and_no_write_creates_its_target`,
  which drives each deployer write,
  `skills/ejryan89-skill-core/scripts/test_file_lock.py::FileLockTests::test_a_link_to_nothing_in_the_files_place_is_refused_and_its_target_never_created`,
  `skills/ejryan89-skill-core/scripts/test_atomic_file.py::ReplaceTrackedTests::test_a_link_at_a_folder_on_the_way_is_refused_before_anything_is_written`,
  the tracked-write policy,
  `tests/validation/fsops_platform.py::FsopsPlatformPolicies::test_tools_write_tracked_files_only_through_replace_tracked`,
  and `skills/ejryan89-skill-core/scripts/test_atomic_file.py::LinkAtTheTargetTests::test_the_platforms_own_exclusive_create_follows_a_link_to_nothing_on_windows_alone`,
  which pins on Windows that its exclusive create follows such a link
- **Search for:** `is_occupied(path) and not is_present(path, other_is_absent=True)`, which names a link to nothing as
  of another kind; `not path.is_file()` or `other_is_absent=True` worded as `is not a file`, which names a missing path
  so too; `.write_text(` or `open(path, "w")` after a reading of absence, or with no reading at all, which follows the
  link; a write of a tracked file under `tools/` or a repository skill's `scripts/` by anything but `replace_tracked`; `open(path, "a")` or `os.open(` with `O_CREAT` and without `O_EXCL`, which create through it too; an
  exclusive create anywhere but `create_exclusive`, `os.open(` with `O_CREAT | O_EXCL` or `open(path, "x")` or
  `"xb"`, which creates through it on Windows;
  `path.resolve()` or `resolved_path(` before a write or a `mkdir` that creates a missing target; a missing path handed
  to a writer that follows it, as `next_role` hands a role's result file to its reviewer; `is_occupied(` asked by a
  reader that names what is there, where `is_there(` answers; and a listing that counts an entry by its name alone, such
  as `_version_from_name(path)` in a comprehension over `iterdir()`.
- **Examples:** #2716, #2771, #3452

### A deletion tried again changes only the entry it was refused for

- **Rule:** A step that makes a file writable to delete it adds the owner's write permission to the mode the file has,
  and never asks it of a link, which hands the change to whatever the link leads to.
- **Why:** The deletion may be refused again, and what is left must still be readable, while a link in a folder being
  removed may lead to a file outside it that the step does not own.
- **Use:** `tree_removal:remove_tree`, the removal of a folder, and `tree_removal:retry_writable`, the one retry under
  it, which `deployer.fsops:remove` and `deployer.fsops:remove_file` give a single file too.
- **Guard:** `skills/ejryan89-skill-core/scripts/test_tree_removal.py::RemoveTreeTests`,
  `tests/deployer/test_fsops.py::FilesystemOperationTests::test_remove_never_changes_what_a_link_it_cannot_delete_leads_to`,
  and `skills/repo-cleanup/scripts/test_repo_cleanup_leftovers.py::LeftoverTests::test_an_orphan_whose_deletion_is_refused_keeps_its_permissions_and_those_of_what_it_links_to`
- **Search for:** `onexc=` or `onerror=` on a `shutil.rmtree(` outside `tree_removal.py`; `.chmod(stat.S_IWRITE)` or
  another mode given whole before an `unlink`; a `.chmod(` of a path no link test read first.
- **Examples:** #115, #822

### A walk of a folder a user names leaves out what the operating system writes there itself

- **Rule:** A walk or listing of a folder a user names leaves out the files the operating system writes beside the
  user's own, recognizing each by its place and its content, never by its name alone, and keeps any other file of that
  name as the user's.
- **Why:** macOS writes an AppleDouble `._<name>` sidecar beside each file and folder it sets an attribute on, on a
  FAT, exFAT, or SMB volume, so a walk that reads every name it matches reads a binary file as a project, an
  instruction file, or a part of a skill; and `._<name>` is a legal name everywhere, so a skip by name alone drops the
  user's own file. Finder writes a `.DS_Store` into each folder it opens, on any volume, which `.gitignore` hides from
  git, so a checkout git calls clean holds one and a walk that refuses or copies every name stops or ships it.
- **Use:** `apple_double:is_sidecar`, the one test of a sidecar given its folder's listing, and
  `folder_walk:is_sidecar_entry`, which applies it to a listed entry that is a regular file by its own metadata, so no
  link, pipe, or device is opened to decide; and `ds_store:is_ds_store`, the one test of the file Finder writes there,
  by its name and its header, which the deployer's tree hash applies to a regular file, and
  `folder_walk:is_ds_store_entry` applies to a listed entry that is a regular file by its own metadata, so
  `folder_walk:walk_files`, `file_presence:listed`, and `file_presence:matching` leave it out. A regression suite lists
  the checkout through the last two as well. A checkout's untracked files, which git lists sidecars among, are read
  through `git_worktrees:changes` or `git_worktrees:untracked_files`, or validation's
  `tests.validation.validation_support:untracked_paths`, each of which drops what `file_presence:untracked_sidecars`
  finds; a tracked file, a sidecar committed by mistake included, stays a change.
- **Guard:** `skills/ejryan89-skill-core/scripts/test_folder_walk.py::SidecarTests`,
  `skills/ejryan89-skill-core/scripts/test_apple_double.py::SidecarTests`,
  `skills/ejryan89-skill-core/scripts/test_file_presence.py::SidecarTests`,
  `skills/ejryan89-skill-core/scripts/test_tree_reader.py::SidecarListingTests`,
  `skills/ejryan89-skill-core/scripts/test_ds_store.py::DsStoreTests`,
  `skills/ejryan89-skill-core/scripts/test_folder_walk.py::FinderStoreTests`,
  `skills/ejryan89-skill-core/scripts/test_file_presence.py::SidecarTests::test_a_ds_store_finder_wrote_is_neither_listed_nor_matched_and_any_other_is`,
  `skills/audit-ai-config/scripts/test_audit_ai_config.py::FinderStoreTests`,
  `skills/audit-skill/scripts/test_skill_inventory.py::test_the_inventory_leaves_out_a_ds_store_finder_wrote_and_counts_any_other`,
  `tests/deployer/test_agents.py::AgentDeploymentTests::test_a_ds_store_finder_wrote_in_the_source_or_a_deployed_folder_is_neither_read_nor_deployed`,
  `tests/validation/python_checks.py::PythonChecksPolicies::test_every_untracked_listing_leaves_out_the_sidecars_macos_writes`,
  `tests/validation/one_helper.py::OneHelperPolicies::test_a_suite_lists_the_checkout_only_through_its_one_helper`,
  `tests/validation/test_one_helper.py::CheckoutListingTests::test_each_refused_form_fails`, and
  `skills/ejryan89-code-review-core/scripts/test_review_canary.py::FixtureChangeTests::test_an_apple_double_sidecar_beside_its_file_or_folder_is_left_out_and_any_other_dot_underscore_file_kept`
- **Search for:** `os.scandir(`, `.iterdir()`, `os.walk(`, `.rglob(`, and `file_presence.matching(` over a folder a
  user names, whose names are matched by `fnmatch.fnmatch(`, `.endswith(`, or a `lambda _name: True`, with no
  `is_sidecar` beside it; a skip of `name.startswith("._")` with no header read, which drops the user's own file; and
  the same walks, or a refusal of each name a folder may not hold, with no `is_ds_store` beside them; and a git
  `ls-files --others` or names-listing `status` read as a checkout's changes outside `git_worktrees` and
  `validation_support`.
- **Examples:** #3109, #3111, #3131, #3176, #4260, #4353

### A user's file reached through a link is written where the link leads

- **Rule:** A writer that replaces a file the user keeps replaces the file a link there leads to, with the mode that
  file has, once it has read the file as the command's own kind, or unread where the path can only be the user's own,
  as `deploy.py configure --reset`'s in the home folder is. Any other writer that never reads the file at its path
  replaces the link itself, never what it leads to.
- **Why:** An atomic replace puts the new file in the link's own place, so a run that read through the link leaves the
  file in the synced or dotfiles folder stale, with nothing to say so. An output made again on each run, such as a
  graph or a profile, has no such file to keep, and its path may lie in a checkout somebody else wrote, whose link may
  lead to any file of the user's: writing through it would overwrite that file. A file a checkout tracks is on that
  side too, since a branch may commit the link.
- **Use:** `atomic_file:replaced_file`, which gives the file to replace and its mode, and refuses a link that leads to
  nothing; `tree_reader:TreeReader.replaced_file`, the same for a script bound to a tree,
  which refuses a link leading out of it first; and `update_pr_dashboard:replacement`, which also refuses a file with
  another hard link or one that is read-only before GitHub is asked.
- **Guard:** `skills/ejryan89-skill-core/scripts/test_atomic_file.py::ReplacedFileTests::test_a_link_gives_the_file_its_last_link_leads_to_and_the_mode_it_has`,
  a test of each writer that calls it, such as
  `skills/curate-agent-memory/scripts/test_memory_audit.py::ReindexTests::test_an_index_linked_to_a_memory_is_refused_by_the_preview_and_the_write_and_the_memory_kept`
  and
  `skills/ejryan89-code-review-core/scripts/test_review_config.py::ConfigCommandTests::test_write_refuses_a_link_to_a_file_that_is_no_configuration_and_changes_nothing`,
  and, for an output,
  `skills/dotnet-dependencies/scripts/test_dependency_graph.py::GraphTests::test_a_link_at_the_output_is_replaced_and_what_it_leads_to_is_never_written`
- **Search for:** `replace_text(`, `replace_bytes(`, `atomic_write_json(`, or `fsops.write_atomic(` given a path an
  argument, a variable, or a default in the home folder names: a file the command reads first, with no `replaced_file`
  or `replacement` before the write, or a `replaced_file(` whose file nothing has read as the command's own and whose
  path may lie outside the home folder (a file only the suite writes, such as a run's record, a lock, or a manifest,
  is innocent).
- **Examples:** #4349

### A grant is earned by a step that names its tool

- **Rule:** A skill's `allowed-tools` grant counts only for a tool one of its steps names.
- **Why:** A grant a step only implies widens what the skill may do with nothing in the skill that needs it.
- **Guard:** `tests/validation/test_skill_grants.py::test_grant_policy_fails_a_grant_whose_tool_a_step_only_implies`
- **Search for:** an entry of `allowed-tools` in a `SKILL.md` frontmatter whose tool name no step's text names.
- **Examples:** #1482, #1579

### The installed release's update runs against the current tree

- **Rule:** The update an installed release runs, which reaches into the fast-forwarded clone, is tested against the
  current tree, so a move of a path it reads fails before it ships.
- **Why:** A rename the release's own update did not expect breaks the one path every installation takes.
- **Guard:** `tests/deployer/test_installed_update.py::test_the_release_names_only_clone_paths_the_current_tree_keeps`,
  `tests/deployer/test_installed_update.py::test_the_update_fails_when_a_commit_moves_a_path_the_release_reads`
- **Search for:** `"$CLONE/` in the installed `update.sh`, and a rename or removal of the path it names.
- **Examples:** #1507, #1607

### A grader is read against the runs it passes

- **Rule:** A script that judges a run is itself checked by reading a sampled passing run against its transcript.
- **Why:** A grader that passes a wrong run fails nothing, and no passing run was ever read to show it.
- **Guard:** `.claude/skills/evaluate-skill/SKILL.md#5-read-the-sampled-transcript`
- **Search for:** a judge in `tools/skill_evals.py` or a scenario's check that sets a pass from a field's presence
  alone; a scenario whose expectation reads only the report the run wrote.
- **Examples:** #1738, #1774

### A literal says what its test means

- **Rule:** A string literal meant as a path or a pattern is raw, or escapes each backslash, so no control escape
  hides in it.
- **Why:** `"\bin"` is a backspace and `in`, and `"C:\temp"` holds a tab, so a test of a rooted path passes without
  ever trying one, and neither ruff nor the interpreter warns.
- **Guard:** `tests/validation/literal_escapes.py::LiteralEscapePolicies::test_no_literal_writes_a_control_escape_where_it_reads_as_a_path_or_pattern`
- **Search for:** `rg -n '"[^"]*\\[abfnrtv][A-Za-z]'` in non-raw strings, where the escape follows a drive letter
  and colon or a slash, or `\a`, `\b`, or `\v` sits beside a word; a non-raw pattern given to `re` holding `\b`; a
  non-raw literal given to `Path` holding any control escape.
- **Examples:** #1904, #1924

### A gate runs the check that owns what it mutates

- **Rule:** A gate that tests a change against checks runs, for each part it changes, the check that reads that part,
  or leaves the part to that check and names it, never a check that cannot see it.
- **Why:** A mutant no run check reads survives every time, costs run time, and is ruled equivalent by hand on every
  pull request that touches it.
- **Use:** `tools.mutation_gate:sanction_table`, `tools.mutation_gate:policy_tables`, which find a module-level
  sanction table and the validation policy that reads it.
- **Guard:** `tests/tools/test_mutation_gate.py::SanctionTableFixtures`,
  `tests/tools/test_mutation_gate_sanctions.py::SanctionTableFixtures`,
  `tests/tools/test_mutation_gate_validation_modules.py::test_every_validation_policy_is_mutated_and_its_fixture_suite_reaches_it`,
  `tests/tools/test_mutation_gate_validation_modules.py::test_every_validation_program_is_mutated_and_its_own_suite_reaches_it`
- **Search for:** a mutant of a module-level `*_ALLOWED` table in the `Mutation gate` step summary; a gate or audit
  that runs a module's suites on what only a policy under `tests/validation/` reads; a new `*_ALLOWED` name with no
  `*_ALLOWANCE` constant naming it in a policy; a folder of checked code, such as the policies under
  `tests/validation/`, that `is_gate_module` leaves out; a ruling on a survivor whose mutant was applied by hand
  rather than through the gate's `unrun` step.
- **Examples:** #1933, #1938, #2174

### A gate runs where the behavior it judges differs

- **Rule:** A gate that judges code whose behavior differs by platform runs that code on each platform where it
  differs, chosen by a rule that reads the code, never a list a contributor keeps, and counts a fault caught on any of
  them as caught.
- **Why:** A mutant whose effect shows only on Windows, such as a path compared by its text, a name NTFS folds, an
  8.3 name, or a junction, survives a Linux-only gate however well it is tested, and each pull request then rules it
  equivalent by hand where the gate's record cannot show it.
- **Use:** `tools.mutation_gate:runs_on_windows`, the rule that sends a module's mutants to the Windows leg, and
  `tools.mutation_gate:verdict`, which counts a mutant either leg killed as killed.
- **Guard:** `tests/tools/test_mutation_gate.py::test_the_windows_leg_runs_the_platform_seam_each_module_that_imports_it_or_holds_its_table_and_each_that_branches`,
  `tests/tools/test_mutation_gate.py::test_the_windows_leg_runs_each_seam_module_claude_md_names_and_each_module_that_branches_on_the_platform`,
  `tests/tools/test_mutation_gate.py::test_the_windows_leg_runs_a_module_that_names_any_token_of_the_platform_catalogue`,
  `tests/tools/test_mutation_gate.py::test_the_windows_leg_runs_an_importer_of_each_seam_module_claude_md_names`,
  `tests/tools/test_mutation_gate.py::SplitRunFixtures::test_a_mutant_that_survives_the_linux_leg_and_the_windows_leg_kills_reads_as_killed`,
  `tests/validation/test_workflows.py::test_a_mutation_job_off_its_shape_fails`
- **Search for:** a survivor ruled equivalent as "Linux-invisible" or "Windows-only"; a gate or canary job with one
  `runs-on` that judges a module importing `platform_support`, `path_keys`, `link_probe`, or `device_names`; a
  hand-kept list of modules or suites a platform leg runs.
- **Examples:** #1932, #1948, #1960

### A local check is the job continuous integration runs, not a cousin of it

- **Rule:** Before a push, run locally every job continuous integration may fail for the change, named by the same
  reading that builds those jobs, never a command that checks the same files another way. A change that another root's
  run reads too, such as a module other roots import or the checkers' configuration, runs every job.
- **Why:** mypy on one file, or the roots checked together at their default strictness, passes a suite that reaches a
  name its module does not export, which the strict run of `tests` refuses, so the pull request learns of it from a red
  Validation run, a test-only push, and a restarted mutation gate.
- **Use:** `type_check_roots:file_type_check_jobs`, the jobs whose roots hold the changed files, and
  `type_check_roots:every_job_reasons`, the changed files that reach every job instead.
  `pull_request:type_checks` prints them with the runner's command that runs them, and `local_checks:local_checks`
  runs, before every push, the runner's pre-push selection, `tests.validation.job_selection:pre_push_jobs`, and those jobs again as on
  Windows, through `type_check_roots:PLATFORM_VARIABLE`, since a type error only Windows' legs find is otherwise first
  seen in CI. A wide change's pre-push selection keeps the jobs that read or run it, but for the near-full runs
  `tests.validation.job_selection:PRE_PUSH_LEFT_OUT` names, so no session runs a near-full validation locally.
- **Guard:** `.claude/skills/implement-change/scripts/test_local_checks.py::LocalChecksTests`,
  `tests/validation/test_python_checks.py::PythonChecksFixtures::test_a_check_for_windows_names_an_error_only_windows_reports_on_any_platform`,
  `.claude/skills/implement-change/scripts/test_pull_request.py::TypeChecksCommandTests`,
  `.claude/skills/implement-change/scripts/test_pull_request.py::test_this_repository_s_roots_map_to_the_jobs_continuous_integration_runs`,
  `.claude/skills/implement-change/scripts/test_pull_request.py::test_this_repository_s_shared_modules_and_checker_files_reach_every_job`,
  `skills/ejryan89-skill-core/scripts/test_type_check_roots.py::FileJobTests`,
  `skills/ejryan89-skill-core/scripts/test_type_check_roots.py::EveryJobTests`,
  `.claude/skills/implement-change/SKILL.md#7-implement`
- **Search for:** `python -m mypy --strict <file>` or `-k '*mypy*'` as the local type check in a pull request or a
  session's report; a CI failure of `static type check (mypy --strict <root>)` on a pull request whose author reports a
  passing local mypy run; `does not explicitly export attribute` in a strict run's log; a CI failure of a root's run
  that a pull request changing only another root's module hit; a CI failure only the Windows legs show, or of a
  policy check or a suite the author's report does not name as run.
- **Examples:** #2019, #2021, #2822, #3366

### A fixture derives what it copies from the source

- **Rule:** A suite that builds a throwaway copy of ejryan89-skill-core's modules copies a module with every module it
  imports, read from the source, and leaves one out only by removing it from the built tree by name.
- **Why:** A hand-kept list of modules to copy is one short as soon as a copied module imports another, and the
  fixture's script then fails with `ModuleNotFoundError` in a suite the change never touched.
- **Use:** `module_closure:copy_with_imports`, given the modules a fixture's script needs, or
  `module_closure:imports_of` for a script of another skill.
- **Guard:** `skills/ejryan89-skill-core/scripts/test_module_closure.py::ModuleClosureTests::test_a_new_import_of_a_copied_module_is_copied_without_any_list_edited`
- **Search for:** a tuple or list of `"<module>.py"` names in a suite next to `write_bytes`, `write_text`, or
  `copyfile` under a path naming `ejryan89-skill-core`; `with_name(module)` in a loop over such names.
- **Examples:** #1939

### Pin a site's output before routing it through a shared helper

- **Rule:** A change that routes existing call sites through a shared helper first pins each site's current output
  against a literal, the bytes it writes, the key it compares, or the line it prints, then converts the site and keeps
  the pin, saying beside that site's test when the conversion changes its output on purpose.
- **Why:** Without a pin from before the conversion, a converted site whose output changed passes, and each site's
  arguments survive the mutation gate in bulk.
- **No guard:** Whether a test pins a site's output is a judgment reading the code cannot settle, so no validation
  policy refuses it. `review-repository`'s `untested-changes` reviewer reports a converted call site whose output no
  test pins, and "Shared code" in [implementing-changes.md](implementing-changes.md#shared-code) states the rule.
- **Search for:** a pull request that replaces `json.dump(`, `json.dumps(`, `.write_text(`, or a `normcase(` or
  `casefold()` comparison with a call to `json_writer` or `path_key` across many sites; a `textual=`, `indent=`,
  `ensure_ascii=`, `sort_keys=`, or `mode=` argument at a converted site that the `Mutation gate` step summary lists
  as a survivor.
- **Examples:** #1948, #1949, #1953, #1957, #1961

### A scheduled read of GitHub's API carries the run's own token

- **Rule:** A workflow's read of GitHub's API sends the run's own read-only token, given to its one command as
  `GH_TOKEN`, to `api.github.com` alone and never on to an address a redirect names, rather than reading signed out.
- **Why:** Signed out, a request from a hosted runner shares that runner address's limit with every other job on it,
  so a scheduled run fails on a limit it does not control.
- **Use:** `tools.runtime_changelogs:authorization`, which gives the token to an https request to GitHub's API host
  alone, sent as an unredirected header.
- **Guard:** `tests/tools/test_runtime_changelogs.py::test_the_token_goes_to_github_s_api_over_https_alone`,
  `tests/tools/test_runtime_changelogs.py::test_a_fetch_sends_the_token_to_the_api_and_never_on_to_a_redirect`,
  `tests/validation/test_workflows.py::test_the_steps_given_the_token_are_the_open_issue_query_the_changelog_watch_and_the_base_check`
- **Search for:** `api.github.com` in a module under `tools/`, `deployer/`, or a skill's `scripts/` that a workflow
  runs and that reads it through `urllib.request` rather than `gh`; a workflow step that runs such a module with no
  `GH_TOKEN` in its `env`; `add_header("Authorization"` or `headers={"Authorization"`, which a redirect carries to
  another host where `add_unredirected_header` does not.
- **Examples:** #2568

### A command that starts Python on every platform names it as each platform does

- **Rule:** A command that starts Python and runs unchanged on more than one platform names it as each platform's
  installers do: `{{PYTHON}}` where the deployer renders it, `sys.executable` from Python, and, in a tracked command
  nothing renders, `python` when the shell finds it and `python3` when it does not, in every shell that runs it: a
  hook Claude Code runs in PowerShell, as it does on Windows without Git Bash, starts `python`.
- **Why:** The Windows installers name Python `python`, and Homebrew, the python.org macOS installer, and most Linux
  distributions name it `python3` alone, so a hook that fails closed and names one of them blocks every call it
  matches on a machine with only the other.
- **Use:** `executable_locator:PYTHON`, the name the deployer gives the interpreter token on each platform;
  `skill_menu:plugin_hook_command`, the command a plugin hook starts Python with in sh and in PowerShell.
- **Guard:** `tests/validation/shell_targets.py::ShellTargetsPolicies::test_shipped_skills_name_python_through_the_interpreter_token`,
  `tests/tools/test_plugin_build.py::test_the_plugins_hook_starts_python_in_sh_and_bash_by_the_name_the_machine_gives_it`,
  `tests/tools/test_plugin_build.py::test_the_plugins_hook_starts_python_under_pwsh_and_exits_with_its_status`,
  `tests/validation/test_skill_layout.py::test_plugin_policy_refuses_what_its_sources_do_not_hold`
- **Search for:** `python -B` or `python -I` opening a hook's `command` in `.claude/settings.json`, in an agent's
  `hooks` frontmatter, or in a plugin's hooks file; `"python"` as the first item of an argument list a program starts,
  where `sys.executable` belongs; `{{PYTHON}}` answered as `python` in an output built once for every platform.
- **Examples:** #2742, #2744

### A stream another program writes is decoded as that program wrote it

- **Rule:** A script decodes the bytes another program writes to it, a hook's event on stdin among them, in the
  encoding that program wrote, UTF-8 for every Claude Code hook event, never with the console's code page.
- **Why:** `sys.stdin` decodes with the console's code page, 1252 on a Windows console, which raises on 0x81, 0x8D,
  0x8F, 0x90, and 0x9D, the last byte of U+201D among them, and reads every other non-ASCII byte of UTF-8 as another
  character, so a hook that reads its event that way fails, or judges other text, on Windows alone.
- **Use:** `console:read_utf8_input`, which reads stdin's bytes as UTF-8 and raises on bytes that are not.
- **Guard:** `skills/ejryan89-skill-core/scripts/test_console.py::Utf8InputTests`,
  `skills/ejryan89-code-review-core/scripts/test_review_guard.py::DiffReadCountTests::test_the_hook_reads_its_event_as_utf8_whatever_the_console_code_page`,
  `skills/ejryan89-code-review-core/scripts/test_review_guard.py::HookTests::test_the_hook_judges_an_event_the_console_code_page_cannot_decode`,
  `skills/ejryan89-code-review-core/scripts/test_review_guard.py::AttemptMarkTests::test_the_stop_hook_reads_its_event_as_utf8_whatever_the_console_code_page`
- **Search for:** `sys.stdin.read(`, `sys.stdin.readline(`, `json.load(sys.stdin)`, or `for line in sys.stdin` in a
  script another program feeds, such as a hook; `text=True` or `universal_newlines=True` with no `encoding=` on a
  `subprocess` call; `open(` of `/dev/stdin` or a pipe with no `encoding=`. A prompt a person answers at an
  interactive console, which Python reads through the console's own Unicode interface whatever its code page, is not
  one.
- **Examples:** #4086

### A reader of another program relies only on what every version it accepts does

- **Rule:** A reader of another program's output or matching relies only on behavior every version the repository
  accepts gives alike, and where releases differ, reads the form whose meaning never changed or handles each answer a
  release gives; a test stands in for the older release, through an injected runner, so the machine's own version
  does not decide whether the older answer is covered.
- **Why:** A behavior a newer release added passes every test on the machines that run them, and on an older install
  the reader quietly answers differently: `release_tags`' `--points-at` peeled one tag level before Git 2.42, so a
  release behind two tag objects went unlisted and the update read its own pin as the user's.
- **Use:** `release_tags:releases_naming`, which peels each release tag still behind a tag object with Git's
  rev-parse rather than trusting for-each-ref's match or its dereferenced fields to peel it.
- **Guard:** `skills/ejryan89-skill-core/scripts/test_release_tags.py::LastReleaseTests::test_a_release_behind_any_number_of_tag_objects_is_listed_on_a_git_that_peels_one_level`
- **Search for:** `--points-at` or a `%(*` field in a `for-each-ref`, `tag`, or `branch` format a script or the
  deployer reads (a test double over fixtures that tag a commit directly is innocent); a flag or format atom a
  program's release notes say was added or changed, read with no version floor in `deployer/tools.py`.
- **Examples:** #2762

### A pytest started on a suite outside the repository pins its root

- **Rule:** A suite that starts pytest from the repository on a suite it wrote outside the repository, such as under
  a temporary folder, pins that pytest's root to the suite's own folder: a pytest.ini written beside the suite before
  the start, or --confcutdir or --rootdir naming the suite's folder.
- **Why:** With no configuration beside a suite, pytest roots at the path the suite and the working directory share.
  On Windows the repository and the temporary folder sit on different drives, so pytest roots at the repository,
  whose confcutdir excludes no folder on the other drive, and collects every folder above the suite, the temporary
  folder every parallel suite writes in among them; matching each entry there against the suite's 8.3 short path
  stats it, and an entry another suite removes meanwhile stops collection with exit 2. The race shows only on Windows
  and only under load, so a suite that misses the rule passes locally and on its own pull request, then fails at
  random on main.
- **Use:** `tests.validation.suite_discovery:PYTEST_INI`, the file written beside the suite, as tests/test_conftest.py,
  tests/validation/test_suite_discovery.py, and tests/tools/test_python_diagnostics.py write it; or one of
  `tests.validation.suite_discovery:ROOT_PINNING_OPTIONS` naming the suite's folder, as
  tests/validation/test_job_pool.py passes --confcutdir.
- **Guard:**
  `tests/validation/suite_discovery.py::SuiteDiscoveryPolicies::test_a_pytest_a_suite_starts_on_a_suite_outside_the_repository_pins_its_root`,
  `tests/validation/test_suite_discovery.py::PytestRootPolicy`,
  `tests/validation/test_suite_discovery.py::PytestScriptRootPolicy`
- **Search for:** `pytest_command(` and `"-m", "pytest"` in a suite that writes the suite it starts under a temporary
  folder; a call into a module whose function starts pytest on the suite it is given, such as
  `python_diagnostics.run_suite(`, on a suite under a temporary folder with nothing beside it; a `sys.executable`
  command naming a repository script that starts pytest on its arguments, such as `run_tool(` running
  `tools/python_diagnostics.py`, given a suite under a temporary folder with nothing beside it.
- **Examples:** #3301, whose `tests/tools/test_python_diagnostics.py` turned main's Windows legs red; #3304, which
  wrote a pytest.ini beside its fixture suites.

### A pytest the repository starts keeps its temporary folders in a base of its own

- **Rule:** Every pytest the runner, the mutation gate, or a repository tool starts is given a fresh base folder of its
  own for the temporary folders its tests make, as pytest's `--basetemp`.
- **Why:** Without one, every pytest process keeps its temporary folders in one base, `pytest-of-<user>` in the
  temporary directory, and each process that ends removes every link there whose target is gone, `pytest-current`
  among them. Two processes ending together race over the same link, and the one whose removal comes second ends its
  session in a FileNotFoundError after its tests all passed. The race shows only when two suites that use `tmp_path`
  end at once, so it fails a required check at random on a pull request that touches neither suite.
- **Use:** `tests.validation.suite_discovery:pytest_base`, the folder `tests.validation.suite_discovery:pytest_command`
  requires as its base, which mypy holds every caller to give. A suite that starts a pytest of its own starts it
  through them too.
- **Guard:**
  `tests/validation/test_suite_discovery.py::PytestBaseFolderTests`,
  `tests/tools/test_mutation_gate.py::ProcessArgumentFixtures`,
  `tests/tools/test_mutation_gate.py::RunSuiteFixtures::test_a_suite_keeps_its_temporary_folders_in_a_base_folder_of_its_own`,
  `tests/tools/test_python_diagnostics.py::BaseFolderTests`
- **Search for:** a command list holding `"-m", "pytest"` with no `--basetemp`, which no guard holds when a suite
  builds the list itself rather than calling `pytest_command`.
- **Examples:** #3317, a suite whose tests all passed failing at session end on a macOS leg.

### Advice for every platform but Windows says what holds on macOS

- **Rule:** A branch, hint, or sentence that covers every platform but Windows says what holds on macOS and on Linux,
  naming each where they differ: the package that meets a floor, a command's name, a path, and a tool's options. A
  script a user's Bash runs keeps to the Bash 3.2 macOS ships as `/bin/bash` and to the options macOS's BSD utilities
  read.
- **Why:** Advice written for Linux into the branches Windows does not take reached macOS unchanged once macOS was
  claimed: a distribution's Poppler and the Xpdf tools where Homebrew's Poppler meets the floor, `python3` notes that
  named Linux alone, and a Bash 4 expansion macOS's `/bin/bash` refuses.
- **Use:** `platform_siblings:listing`, the branches and sentences that cover every platform but Windows and name
  Linux alone, for the session to judge, since a Linux-only fact there is often right.
- **Guard:** `tests/validation/shell_targets.py::ShellTargetsPolicies::test_shell_scripts_use_no_bash_4_form_and_no_option_only_gnu_s_utilities_read`
- **Search for:** `rg -n 'sys\.platform (?:==|!=) "win32"|os\.name (?:==|!=) "nt"|WINDOWS' -g '*.py'`, each branch
  that covers every platform but Windows read for `Linux`, `distribution`, `apt`, `/proc/`, `xdg-open`, or
  `systemctl` with no macOS term; `rg -n -i 'on linux' -g '*.md'` in a sentence that also names Windows, `python3`, or
  a `bin/` path, and no macOS term.
- **Examples:** #4275

### A read of a checkout never writes its index

- **Rule:** A read of what a checkout holds or has changed takes no lock on its index: its status through
  ejryan89-skill-core's `git_worktrees.changes`, and its changes against a commit through
  `working_tree_changes.changed_since`, or, for a patch, which compares content itself, a `diff` given `NO_REFRESH`
  first.
- **Why:** git refreshes each index entry whose stat data no longer matches its file and writes the index back under
  `index.lock`, and `--no-optional-locks` stops that for `status` but not for `diff`, so a commit made in the same
  checkout during the read fails on the lock. Turning the refresh off alone lists a file touched but unchanged as
  modified, so the listing settles what that read cannot on a throwaway copy of the index. `git hash-object` cannot
  settle it: it reads no index, so it converts the line endings of an unchanged file whose stored copy holds CRLF.
- **Use:** `git_worktrees:changes`, `working_tree_changes:changed_since`, `working_tree_changes:NO_REFRESH`
- **Guard:**
  `tests/validation/one_helper.py::OneHelperPolicies::test_a_checkout_s_status_is_read_only_through_its_one_helper`,
  `tests/validation/one_helper.py::OneHelperPolicies::test_a_checkout_s_changes_against_a_commit_are_read_only_through_their_one_helper`
- **Search for:** `"status"` or `"diff"` given to git outside those helpers, a `diff` naming at most one revision and
  no `--cached`, `--staged`, or `--no-index`; `git describe --dirty`, which writes the index whatever the options;
  a `git diff` or `git status` in a Bash or PowerShell script outside the suites; `hash-object` given a file of a
  checkout, its answer compared with the object git holds.
- **Examples:** #3256, #3260, #4819

## Prompt patterns

These patterns are about the prompts that do the work: a skill's steps and description, a reviewer's instructions,
and the brief a session or subagent is started with. Each records a time an agent had to be set right because a prompt
left something out or never pointed it at a rule, and each **Prompt** names where the instruction lives in the
repository. A brief written for one session lives outside it, so its pattern names the repository's prompt that the
brief repeats or stands in for.

### A prompt names the exact command for each check it asks for

- **Rule:** A step or a brief that asks for a check names the command that runs it, or a script that prints that
  command, never the check by name alone.
- **Why:** Given "run the title and body checks" or "mypy on the changed files", an agent picks its own command, and
  picks either the full local validation or a cousin of the job continuous integration fails.
- **Prompt:** `.claude/skills/implement-change/SKILL.md#7-implement`, `docs/implementing-changes.md#validation`,
  `.claude/skills/change-skill/SKILL.md#5-verify`, `.claude/skills/implement-change/references/brief.md`
- **Use:** `pull_request:type_checks`, which prints the type-check jobs a change runs with the runner's command for
  each.
- **Guard:** `tests/test_run_validation.py::PullRequestOnlySelection::test_a_title_or_a_body_alone_runs_only_the_pull_request_checks_and_says_so`,
  `.claude/skills/implement-change/scripts/test_pull_request.py::TypeChecksCommandTests`,
  `.claude/skills/implement-change/scripts/test_fix_brief.py::test_the_rules_name_the_exact_command_of_each_check_they_ask_for`
- **Search for:** `rg -n '[Tt]itle and body checks|on the changed files|[Pp]olicies pass' -g '*.md'` where no command
  follows on the same line or the next; a brief's checks line that names a check, such as the policies or mypy,
  without its `-k` selector or the script that prints it.
- **Caught by:** the maintainer, and continuous integration's strict type-check job.
- **Examples:** #1790, #1792, #2021, #3113

### A prompt reaches every rule its step must meet

- **Rule:** A step's prompt states each rule held elsewhere that the step must meet, or sends its reader to it by a
  command or a named section, and a lesson learned from a miss is carried into that prompt in the change that learns
  it, not left only where it is recorded.
- **Why:** A rule in `CLAUDE.md`, a design row, or this catalogue that the followed prompt never reaches is met only
  when continuous integration or a reviewer refuses the work, and then again by the next change that follows the same
  prompt.
- **Prompt:** `.claude/skills/change-skill/SKILL.md#5-verify`,
  `.claude/skills/implement-change/SKILL.md#4-size-gate-and-lessons`,
  `.claude/skills/implement-change/references/brief.md`
- **Use:** `change_skill:owed`, the regenerations and gates a skill change owes, read from its diff;
  `lessons_patterns:listing`, the patterns the files a change will touch meet, listed before it is planned.
- **Guard:** `.claude/skills/change-skill/scripts/test_change_skill.py::GateTests`,
  `.claude/skills/implement-change/scripts/test_lessons_patterns.py::test_a_pattern_is_met_by_a_file_that_is_a_module_its_use_names`,
  `.claude/skills/review-repository/scripts/test_review_repository.py::ManifestTests::test_every_module_a_trust_boundary_module_imports_is_routed_or_named_outside_the_boundary`,
  `.claude/skills/implement-change/scripts/test_fix_brief.py::test_the_rules_name_the_exact_command_of_each_check_they_ask_for`
- **Search for:** `rg -n '^- A pull request that changes|cites its .evaluate-skill. run' -g CLAUDE.md`, each gate
  checked against what `.claude/skills/change-skill/SKILL.md` runs; a new import into a module
  `TRUST_BOUNDARY_SCRIPTS` lists with no route in `specialists.json`; a review finding on a pull request that a
  pattern of `docs/lessons.md` already names.
- **Caught by:** a quality pass over a repository skill, continuous integration's routing test, and review-prs.
- **Examples:** #1134, #1136, #2924, #3130, #3163

### A step whose answer is fixed is a script, not prose

- **Rule:** A step whose outcome follows from its inputs, such as finding a named file, counting matches, or working
  out which gates a diff owes, is a tested script the prompt runs, and the prompt says to act on the lines it prints.
- **Why:** Left to prose, each runtime and model does the step its own way with whatever tool it has, ties and hidden
  folders are decided differently from run to run, and no test holds any of it.
- **Prompt:** `skills/review-document/SKILL.md`, `.claude/skills/change-skill/SKILL.md#5-verify`
- **Use:** `review_document:resolve`, the one path a document named by its file name alone is at;
  `change_skill:owed`.
- **Guard:** `skills/review-document/scripts/test_review_document.py::ResolveTests`,
  `tests/fixtures/skill-evals/review-document/by-name`, which evaluate-skill runs on each model and judges by whether
  the session ran the resolve command rather than searching,
  `skills/audit-skill/scripts/test_skill_inventory.py::test_a_deterministic_prose_shape_is_its_cue`
- **Search for:** `rg -n '[Ff]ind (it|the [a-z]+) (under|in) |[Ss]earch for the |[Ww]ork out which ' -g SKILL.md`
  in a step that runs no script for it; a `SKILL.md` step that lists the cases an agent decides by reading its own diff.
- **Caught by:** review-prs, a quality pass, and evaluate-skill.
- **Examples:** #1136, #2991, #2995, #3001, #3049

### A skill's description and model fit the smallest model that reads them

- **Rule:** A skill's description names the requests that start it, so that the smallest model a runtime may run is
  led to the skill before it acts, and no skill pins the model its steps run on.
- **Why:** A description a small model does not follow lets it do the work by hand with `git diff`, `find`, or
  `gh pr diff`, and a pinned small model holds for the whole turn and misses findings a larger one reports.
- **Prompt:** `skills/curate-agent-memory/SKILL.md`, `skills/review-document/SKILL.md`, `skills/review-prs/SKILL.md`,
  `skills/audit-skill/SKILL.md`
- **Guard:** `tests/ai-config/test_cross_skill_contracts.py::CrossSkillContractTests::test_no_skill_pins_a_model`,
  `tests/fixtures/skill-evals/curate-agent-memory/description`,
  `tests/fixtures/skill-evals/review-document/description`, `tests/fixtures/skill-evals/review-prs/description`, the
  trigger scenarios evaluate-skill runs on each model
- **Search for:** `rg -n '^model:' -g SKILL.md`; `rg -n 'description [0-9]+(/|&#47;)[0-9]+' -g skill-evaluations.md`, a
  row whose description count, its slash plain or escaped, passed fewer than it ran, on any model.
- **Caught by:** evaluate-skill's trigger scenarios, and use.
- **Examples:** #1549, #2957, #2963, #2965

### A reviewer prompt is read against the code and the platforms it describes

- **Rule:** A reviewer's instructions state only what the code they describe does now, name only tools every runtime
  the reviewer runs on gives it, and, for a check of a fix's siblings, name the other forms the fixed effect takes; a
  change to that code changes the instructions in the same pull request.
- **Why:** A reviewer led by a rule the code replaced, or told to use a tool its runtime leaves out, misjudges or
  cannot search, and passes what it should report.
- **Prompt:** `agents/code-review-reviewer.md`, `.claude/skills/review-repository/references/untested-changes.md`,
  `.claude/skills/review-repository/references/sibling-spellings.md`
- **Guard:** `tests/fixtures/skill-evals/review-repository/input-body`, which evaluate-skill runs on each model
  and which fails a review in which sibling-spellings raises no MUST_FIX Missed sibling on the fix's added lines whose
  cited code starts at a line the open form passes through and whose title names that form, by its option or by what it sends.
  Whether the rest of an instruction still matches the code it describes is a judgment no policy can read:
  validation compares each rendered reviewer prompt with its sample under docs/runtime-prompts, which shows a change
  in the prompt but not drift in the code it describes. The release audit and the twin sweep before each tag read the
  instructions against the code, and "Documentation" in
  [implementing-changes.md](implementing-changes.md#documentation) states the rule.
- **Search for:** `Grep or Glob` or `Glob and Grep` in a reviewer prompt or `agents/code-review-reviewer.md`, where a
  runtime that lists `Bash` leaves both out; a sentence of a file under `.claude/skills/review-repository/references/`
  or `skills/ejryan89-code-review-core/references/` that names a rule or an output line a script in the same change
  replaced; `other reviewers` or `another reviewer` in such a file, where a route gives the question to no other.
- **Caught by:** an outside audit, the guidance audit, and outside review passes.
- **Examples:** #1642, #2144, #2471, #2698
