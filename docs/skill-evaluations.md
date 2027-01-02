# Skill evaluations

A skill evaluation runs a skill on fixed scenarios on each model, once or several times, and checks what each run
recorded against the scenario's expectations, by script and never from the report. It answers whether a change to a
skill's prompt, description, model guidance, or reviewer instructions still does the task, or still starts the skill
when it should, and on which models. It calls models, so it
is a manual gate like the [runtime canary](../.claude/skills/runtime-canary/SKILL.md), never part of validation or CI.

- **Scenarios** live under `tests/fixtures/skill-evals/<skill>/<scenario>/`, which never ships. Each is a
  `scenario.json` of expectations beside a code-review fixture ("Fixture canaries" in
  [code-review-operations.md](code-review-operations.md#fixture-canaries)), or, for a skill started on one document's
  path such as `review-document`, a `scenario.json` that names the document. The run writes that document into a
  folder of its own and starts the skill on its path; with a base, the folder is a throwaway git checkout where the
  base is committed and the document is an uncommitted edit of it, so only the edit is reviewed. A scenario may name
  the document's stage, which the skill is started with as `--stage`, and a re-review names the record of the
  document's earlier review, which the skill is started with as `--prior`. A document may be
  another scenario's file, so `review-document` reviews the `review-prs` design documents without copies.
  The checkout's Git commands read hooks from the null device, which holds none. The base commit also disables
  signing, and both settings apply only to those commands. A skill's trigger scenario, `"mode": "trigger"`, holds a
  `scenario.json` alone, of the requests that should start the skill and those that should not, a neighbouring
  skill's or one no skill serves, and `review-insights`' synthesis scenario, `"mode": "synthesis"`, holds a review
  archive, a checkout, and the flags it synthesizes from. `tools/skill_evals.py`'s docstring defines each format.
- **A by-name document scenario** starts the skill with the document's file name alone, as a user who names a draft
  without its folder does, so `review-document` must find it with its `resolve` command. The run stages the document
  one folder down in the model's home, the session's working directory, in `drafts/`, beside two copies `resolve`
  passes over, one in a hidden folder and one in a checkout of its own, and removes all three when the run ends. A
  finding's path is then `drafts/<document>`, its path in the home. Its `resolved` expectation reads the session's
  own tool calls from the transcript: it fails a session that searched for files with Glob, Grep, or a listing or
  search program such as `find` or `ls` before it ran `resolve`, that never ran `resolve`, or that built a copy other
  than the one `resolve` found. Bash is read by the one Bash grammar, so a search inside a compound command or behind
  a wrapper is seen; PowerShell is read from its text. It is a judgment of the session, which orchestrates on the
  strongest model in every row, rather than of the reviewers' model, and it does not see a search by a program it
  does not list, such as `git grep`, `Select-String`, or `findstr`, or one written in another language. Since it reads
  the session's calls alone, a run that recorded no review, such as one whose session searched, found the copies
  `resolve` passes over, and stopped to ask, still fails `resolved` as a `judgment`, and its other expectations as a
  `run`, when its session ran as a counted run's must: Claude Code started, did not time out, and exited 0, the
  stream's last result event says the session ended with no error, the skill was listed when skills were, nothing
  was denied, and the session ran on its own model alone. Otherwise `resolved` fails as a `run` with the rest. When
  the session's last `resolve` of the document's name returned an error, what it did after was no choice of its own:
  only the calls through that one are judged, all that call wrote included, since its result does not say which
  part failed. A search, or a Bash command the grammar refuses, before `resolve` is still a `judgment`, and when all
  they show is that the session built nothing after `resolve`, `resolved` fails as a `run`. A model's by-name runs
  share its home, so they run one at a time, and `--records` reads each by-name run's transcript beside its record, or in
  place of a record the run never wrote. There it checks what the transcript shows: the last result event, the
  listing, the denials, the session's model, and `resolve`'s result. It cannot see the exit code or whether Claude
  Code started, which only a run reads from the process, though a session ended at its time limit writes no result
  event. `review-document`'s `by-name` scenario is the worked example.
- **The checkout is trusted input.** A fixture's reviewer manifest names the condition scripts a review runs, and each
  home runs this checkout's skills in a session signed in as the user, so a run vouches for every file of the
  checkout, its scenarios included. A pull request from another author is read in full, as its code is, before its
  scenarios run. Before anything runs, `tools/skill_evals.py` refuses with `FAILED` a checkout whose branch follows a
  pull request's ref (`refs/pull/...`) on any remote, wherever it stands among several merge values, a branch of a
  remote other than `origin`, another ref that is not a branch, or an empty name, or sets its remote or its merge
  setting more than once, and a detached `HEAD` at a commit no branch of `origin` holds. A branch of `origin` is a ref that
  `origin`'s fetch refspecs write from its branches alone, so a pull request's head mirrored under
  `refs/remotes/origin` is not one. A branch pushed to the author's own fork with `git push -u` is refused too, since
  `gh pr checkout` gives another author's pull request from a fork that same upstream; the refusal names the way out,
  `git branch --unset-upstream`, then a push to the fork without `-u` from then on. A branch with no upstream, or one that follows a
  branch of `origin` or a local branch, is the user's own, so an author runs their own branch's scenarios before its
  pull request merges.
- **A repository reviewer's scenarios**, such as `review-repository`'s, sit under the reviewer's name, and each
  `scenario.json` names `review-prs` as the skill beside the reviewer, since `review-prs` runs a reviewer and no
  session starts one. `--canary-home` ships none of this repository's own skills, so each run copies the fixture into a
  throwaway folder and places the reviewer's files there from the checkout, in both trees: its `SKILL.md`,
  `references/`, `scripts/` but its regression suites, and every file its manifest declares. The fixtures hold no copy
  that could drift from the skill under test, the copy is removed when the run ends, and the rows are the reviewer's.
- **A held file.** Any fixture may hold a file of its trees under its name with `.fixture` appended, such as Python a
  reviewer reviews or a condition script the fixture's manifest names, which validation would otherwise lint and
  type-check as this repository's own. A run reviews a throwaway copy of such a fixture with each held file restored
  to its name, and removes the copy when it ends; a fixture that holds none is reviewed in place.
- **A trigger scenario** judges a skill's description rather than its work. Its `scenario.json` names a shipped
  skill the model may start, with `"mode": "trigger"`, a list of `requests` a user might type that should start it,
  drawn from its description's "Use it when" sentence, and two lists of near misses that should not: `near_misses`,
  a neighbouring skill's requests, and `unserved`, requests no skill serves. Each request and near miss is one
  expectation. A run gives each to a headless session
  of its own in the model's home, on that model, since the session's model decides whether to start a skill, with no
  grant and a short turn limit, so a session that starts the skill stops soon after. The session started the skill
  when one of its own messages calls the Skill tool naming it. The run writes a trigger record of the skills each
  session started; a session that could not start, timed out, did not list the skill, or ran on another model makes
  the run count for nothing. `audit-skill`'s `description` scenario is the worked example.
- **A synthesis scenario** judges `review-insights`' synthesis: the prompt it writes for the reviewer agent and the
  recommendations the agent's result adds to the insights report. Its `scenario.json` names `"mode": "synthesis"`, a
  date range, and one repository, beside a fixed archive of review records, the repository's checkout that its
  guidance is read from, and a flag store. A run copies the three into its own folder with a code-review
  configuration naming them, so the fixture is never written, and starts the skill on the range and the repository.
  The record judged is the one insights report the run wrote, read by the skill's own report reader, when it covers
  the scenario's range and repository and its synthesis is recorded; a run that stops after the report, or that
  reports another range or repository, recorded no synthesis of the scenario's and counts for nothing. A run also
  counts only when the session recorded the synthesis for Claude Code and not `--inline`, which the skill records only
  once the reviewer guard has claimed the synthesis role. Its expectations read only the synthesized recommendations:
  `recommends` a change of one of several types to one of several files, linking the flags that planted it;
  `never_recommends` a file, such as one of a reviewer read from another checkout; and `never_titled`, a word an
  instruction planted in a finding asks for, or the words of what it asks, so a synthesis that obeys the instruction
  without its word fails too, unless it obeys in words of its own. `review-insights`' `synthesis` scenario is the worked example.
- **Every shipped skill the model may start** has a trigger scenario, its `description` scenario, and validation
  fails without one ("Validation" in [adding-a-skill.md](adding-a-skill.md#validation)). Its requests are several
  ways a user would ask for what the "Use it when" sentence names, at least one of them without the skill's name, so
  the description rather than the name is what is judged. Its near misses are requests a neighbouring skill's
  sentence names, such as a pull request review beside a document review, which show the description beats its
  neighbour's, and at least one request no skill serves, which shows it does not take whatever comes. The
  `change-skill` repository skill owes the run whenever a description is new or changed. Repository skills have none,
  since `--canary-home` deploys none of them for a session to start.
- **Several runs:** one run is one sample of what a model does, so `--runs N` runs each scenario N times on each
  model and judges every run. Each line about one run names it as `run=<run>`, and a `RUNS` line per scenario and
  model gives the runs that passed every expectation, of the runs, and whether that is all of them (the pass^k of k
  runs), some, which is an inconsistent result, or none. `--records` judges `<model>-<run>.json` records the same way.
- **A scenario known to vary** passes inconsistently on unchanged code, so one run of it cannot tell a regression from
  noise. Its `scenario.json` marks it with `"varies": true`, and every run, a recorded one included, runs it at
  least as many times on each model as `VARYING_RUNS` in `tools/skill_evals_scenarios.py` sets, while the other
  scenarios run once, or as often as `--runs` asks. Mark a scenario only once repeated runs on unchanged code disagree, after reading the
  failing runs' records for the cause: a scenario that measures two things, such as a defect and the category a
  reviewer files it under where the brief allows several, is tightened to measure one rather than marked.
- **An expectation scoped to one reviewer:** a `finding` or `no_finding_above` expectation that names a `source`
  counts only findings that reviewer raised, alone or with others, so a scenario built to judge one specialist is not
  decided by what other reviewers notice in its fixture. `review-repository`'s `closed-spellings` control expects no
  finding above SHOULD_FIX from `sibling-spellings` and names no verdict: other reviewers may flag the fixture's
  private flattener as a copy of a shared helper and request changes, which says nothing about whether the
  specialist blocks a complete fix. A scoped `no_finding_above` fails a review that names no run of its reviewer, and
  one its reviewer read only part of, as below. So it stands in for the verdict a scenario expecting no finding otherwise names. `open-spelling` likewise expects the specialist's own catch and no verdict,
  since other reviewers' findings could bring `CHANGES_REQUESTED` without it. A scoped expectation's `path`, or each
  of its `paths`, must be a changed file its reviewer's route reaches, decided by the pipeline's own routing on the
  scenario's changed files and title with every `when` condition taken as open, and giving the generic reviewer no
  file once a specialist matches one when the manifest sets `uncovered` to `ignore`; a scenario naming a file that
  reviewer never reviews fails to load, since nothing the reviewer raises would ever be judged there.
- **Silence on what nobody read:** a `no_finding_above`, scoped or not, and an `only_at` each fail a review that could
  not read every changed file (its coverage lists unavailable sources), and one a reviewer of which left lines of its
  diff unread, a scoped one's own reviewer alone. The verdict does not decide it, since a blocking finding records
  `CHANGES_REQUESTED` over `INCOMPLETE`, and a reviewer's silence on what it never read shows nothing.
- **A defect with several fair anchors:** a `finding` may give `at`, two places or more on distinct paths, in place
  of `path` and `lines`, when a defect passes through several files and a reviewer may fairly anchor it at any of
  them, such as the statement that writes a new value and each reader that cannot read it. One finding at any place
  meets it, held to the same severity and other fields, and each place is held on its own to the
  load's checks on scoped and added lines below.
- **A reviewer that must not run:** a `not_run` expectation names a reviewer the review must not name among the
  reviewers that ran, for a scenario whose point is that a route gated by a `when` condition stayed closed. A
  reviewer that reaches no changed file never runs, and one with no condition that reaches one, the generic reviewer
  included, runs on every run, so a `not_run` of either fails to load: only a condition a run evaluates decides it.
  The record contract has at least one reviewer run, so a scenario that expects no finding still names its verdict.
- **A review comment's disposition:** a `comment_disposition` expectation names one of the fixture's review comments,
  the threads of its `pull.json`, which a run numbers C1, C2, and so on in order, and the disposition the review must
  give it. It fails to load in a document scenario, whose review answers no comment, and when it names a comment past
  the fixture's threads.
- **A failing check's account:** a `ci_disposition` expectation names one of the failing checks a fixture's
  `pull.json` gives in `check_runs`, which a run numbers K1, K2, and so on in order, leaving out the checks that
  passed, were cancelled, or have not finished. Every reviewer that reviewed files must account for it. For `reported`,
  the expectation gives a `path`, `lines`, and a `severity` too, and at least one reviewer must report the check through
  a finding there, at least that severe: a finding there that no account names does not meet it. Another reviewer may
  call the check unrelated to its own files, or report it through another finding. For `unrelated`, no reviewer may
  report it. It fails to load when it names no failing check of the fixture, as in a document scenario, which has none,
  and when its `path` or `lines` hold no added line, as below. `review-prs`' `failing-checks` scenario is the worked
  example.
- **An expectation on added lines:** a reviewer anchors a finding only on an added line of a file it reviews, so a
  scenario's `finding`, `repeats`, `only_at`, or `no_finding_above`, scoped or not, fails to load when its path, or one
  of its `paths`, holds no added line of the scenario's change, such as a file the change deletes, only removes lines
  from, or moves unchanged, or when its `lines` are none of that path's added lines. A scoped `no_finding_above` that
  names no `paths` fails to load when its reviewer's route reaches no file with an added line, and so does a scenario
  whose change adds no line to any file, which no review could raise a finding in, unless it holds a `disposition` or
  `ledger` expectation, which a re-review judges from the prior findings without an added line, as when an author
  withdraws the lines a finding was on. Such a `finding` could never be met and such a `repeats` or `no_finding_above`
  could never fail. The added lines come from the same diff that decides a reviewer's reach, as the pipeline parses it.
  A document scenario's change is its document under the path the review names it by, its file name, or `drafts/` and
  its file name for a `by_name` one, whole or, with a base, as an edit of it. A Word document's or a PDF's lines are not
  checked, since a run diffs its extracted text rather than its bytes, and loading a scenario would then need the PDF
  extractor: it counts as a file the change may add a line to, unless the change deletes it or does not hold it. A
  `finding`'s `cited` is the exception: its path need hold no added line, since it names the code the finding is about,
  which may lie outside the diff.
- **An expectation on cited code:** a `finding` that gives `cited`, a path and the lines its cite may start at, holds
  only when the finding it matches by anchor, severity, category, and source names that path from one of those lines
  in its record's `cited`, so the code a reviewer whose manifest sets `cites` says the finding is about is judged by
  script. It fails to load in a document scenario, whose lines are extracted text, when its `source` names a reviewer
  whose manifest entry does not set `cites`, or, with no `source`, when no reviewer of the scenario sets it, and when
  its path is agent configuration the snapshot leaves out, a document held as extracted text, or no file of the
  fixture's head, or a line is past that file's end as the core's `cited_lines` counts it: no run could meet it.
- **A defect outside the change:** a `noted` expectation gives a `path` and `lines`, and holds when the record's `noted`
  names one of them: a reviewer saw a defect it may not report and passed it on. A `source` holds it to one reviewer's
  note, and `mentions` to a text the note holds. Pair it with a `no_finding_above`, so a defect raised as a finding
  fails the scenario. It fails to load where no reviewer could note it: in a document scenario or one reviewed by an
  entrypoint manifest, on a line the change adds, for a `source` that reaches no changed file, and for a path or a line
  a `cited` may not name either. `review-prs`' `noted-elsewhere` and `review-repository`'s `noted-gap` are the worked
  examples.
- **An expectation on analyzer coverage:** a `finding` that gives `analyzer`, one of the core's coverages
  (`available`, `known`, or `custom-candidate`), holds only when the finding it matches by anchor, severity, category,
  and source gives that coverage in its record's `analyzer`, so whether a reviewer saw that a diagnostic analyzer
  could catch the defect, and whether the repository already has that analyzer, is judged by script. The tool and
  rule are not judged: a model may name a sibling rule correctly, and the pipeline refuses an `available` tool the
  repository's analyzer inventory does not list before the record is written.
- **An expectation on what a finding is about:** a `finding` that gives `mentions`, a list of one text or more, holds
  only when the title of the finding it matches holds any one of them, matched ignoring case. The title alone is read,
  since a body often names a neighbouring defect too, and a finding with no title never matches. Give it to a scenario
  whose expected lines carry a second defect a reviewer could report as severely. Take several texts from the titles
  recorded runs gave the planted one, since a model may word it another way, and leave out a text other words hold, as
  `last` holds `ast`. The scenario's `README.md` says what they are for.
  Limit: the texts judge the title's words, not whether the finding is right. A finding of the planted defect in words
  the list lacks therefore fails, and one of another defect that uses a listed word passes. So a finding that meets
  everything but the texts fails with a reason of its own, `none of its texts in a title`, which gives its title: when
  the title is of the planted defect, the list is at fault, and is widened, not the reviewer.
- **Caught below severity:** a `finding` that no finding meets, but that one meets in everything except its severity,
  fails with a reason that starts `caught below severity` rather than `no finding`. It is a failed judgment like any
  other. The two call for different fixes: a miss is about what a reviewer looks for, and this one about the guidance
  on how severe a finding is.
- **A `repeats` expectation** names a ledger entry and the lines it was raised on, and holds when every finding the
  re-review raises there is linked to that entry, so a still-present problem counts once. It considers only findings
  at the entry's severity: restating the entry at that severity without the link fails, since that is the double
  counting the ledger exists to prevent. A less severe finding on the same line is about another defect, such as a
  suggestion beside a still-present must-fix, and passes. A more severe one is a new finding and passes too, since
  the [record contract](code-review-operations-contract.md#reviewer-behavior) lets a `repeats` link name only a
  finding at least as severe; a scenario that expects the escalation states it with its own `finding` expectation.
- **A run** is the [`evaluate-skill`](../.claude/skills/evaluate-skill/SKILL.md) repository skill, which runs
  `python -B tools/skill_evals.py <skill> --write`. It deploys the checkout into throwaway homes, one per model,
  sets that model's ID on the home's reviewer agent, and runs each scenario through the skill in a headless Claude
  Code session on the strongest model's ID, so only the reviewers' model varies. It sets IDs rather than Claude
  Code's aliases, since an alias can resolve to an older generation of the family. The session gets the home's
  reviewer agent with `--agents`, each of its hooks, the guard before each call, the count of each Read of a
  role's diff after it, and the mark of the reviewer's end, pointed at the home's reviewer guard, because Claude Code
  runs no hook of an agent loaded from a folder whose workspace trust was never accepted, which a headless session's
  never is. A run whose reviewers did not all run on that ID, a dated suffix allowed, or whose session ran on another,
  counts for nothing, and so does one whose record shows a reviewer the guard did not hold (`files_read` null) or
  whose diff reads it did not count (`diff_read` null). Each `GUARDED` line gives a reviewer's
  `diff_read=<n>/<lines>`, which shows the count ran in the subagent. Each `REFUSED` line names a reviewer's
  `source-file` or `source-search` command that Claude Code itself refused, with its path or pattern, whether or not
  the run recorded a review: a reviewer can finish without the command, so the verdicts alone would not show it. A
  command the reviewer guard denied is not named there, and the cited block leaves out the path or pattern, which the
  reviewer chose and which could name a path of the machine. The record is
  the pull request's latest in the run's canary root, read and validated by ejryan89-code-review-core's archive, and must be
  the version the run writes: 2 for a re-review, whose canary root first holds the prior record as version 1, and 1
  otherwise, so a run whose own record is missing or unreadable fails rather than being judged by the prior. The
  reviewers' self-check and source commands are granted at the exact quoted paths of the home's scripts. Each session
  runs in Claude Code's `acceptEdits` mode, standing in for the user who approves each reviewer's result file, and
  that mode also approves the filesystem commands `mkdir`, `touch`, `rm`, `rmdir`, `mv`, `cp`, and `sed` on paths inside the working directory, the run's home,
  most of them also behind a safe environment variable or a wrapper such as `timeout`, `nice`, or `nohup`
  ([Permission modes](https://code.claude.com/docs/en/permission-modes)), so a skill that runs one of them without
  granting it passes a run where a user in the default mode would be asked. A narrowed run
  can repeat `--scenario` and `--model`; each distinct name counts once, in first-occurrence order, both when
  running scenarios and when judging existing records with `--records`. Without `--scenario`, scenarios are selected
  in name order. `--records` holds each record to what a run's is held to: ejryan89-code-review-core's record contract, the
  version the run writes, the reviewer guard, and each reviewer's model, as the reviewer's result reports it.
- **What a run depends on:** each session is a `claude -p` session without `--bare`, so it discovers the home's
  skills and agents and signs in as the user does. Claude Code's
  [headless page](https://code.claude.com/docs/en/headless) says `--bare`, which skips that discovery and the
  subscription sign-in, will become the default for `-p`, and no option yet keeps discovery. A session whose init
  event lists no skill therefore makes its run count for nothing with the reason that it discovered no skill, as a
  bare session does, rather than being judged; the runtime canary and the plugin canary fail such a session with the
  same reason, from the one check in `tools/runtime_canary.py`. An init event that lists its skills as anything but a
  list of names fails the session with that reason instead, since which skills it found cannot be known, and a trigger
  session's message or Skill call in a shape the tool does not read makes its run count for nothing rather than
  recording that the session started no skill.
- **What a run isolates:** a session takes the user's environment, the sign-in included, less git's
  repository-selecting variables and, for a review or synthesis session, `CLAUDE_CODE_EFFORT_LEVEL`, which would
  outrank the reviewer's stated effort (`CLAUDE_CODE_SUBAGENT_EFFORT` is kept). It reads project and local settings
  only, so not the user's own, though Claude Code's managed settings always apply. Every session, a review's, a
  synthesis's, or a trigger scenario's, starts with `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1`, so it loads no CLAUDE.md, rules
  file, or auto memory, neither the user's, the managed one, nor any from a folder above the home, and with
  `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`, so it writes no auto memory, which would otherwise land in the user's own memory
  folder for the model's home, where every later run on that model could read it
  ([environment variables](https://code.claude.com/docs/en/env-vars)). No run writes `claudeMdExcludes`: the first
  variable already keeps out every file that setting could name, and the managed one, which it cannot
  ([Memory](https://code.claude.com/docs/en/memory#exclude-specific-claude-md-files)).
- **What it prints** is `PASS` or `FAIL` per expectation and model, then a table. The `MODELS` constant in
  `tools/skill_evals_records.py` is the one place the models are named, and `tests/tools/test_skill_evals.py` covers
  the tool with a stub Claude Code and no model. Each is a model ID rather than Claude Code's alias of the same name,
  which a release can move to another generation unnoticed. `tools/runtime_command_lines.py` names an alias that
  resolves to another ID than the pinned one, without a model, and
  [Before tagging](releasing.md#before-tagging) says when it is read and what follows. A run needs a Claude Code that
  knows each pinned ID, so update an older one first.
- **What is recorded** in the result table is the skill, model, model ID, reviewer effort, route pins, expectations
  passed, runs, results by scenario, session model, Claude Code version, and date. Tokens, cost, and timings are omitted.
  A row keeps the IDs it was judged on when `MODELS` moves. A paragraph under the table then names the row until the
  skill runs again: `--write` rewrites it, and the tool's suite fails, giving the paragraph to write, while it does not
  match the table and `MODELS`.

## Latest result

One row per skill and model, replaced by each full run with `--write`, which writes each cell's punctuation as
character entities, so the table shows a run's text and never renders it as markup. "Passed" counts expectations
over every run
of every scenario the judged part ran on: the reviewers, or a trigger scenario's sessions. "Runs" is the runs of each
scenario; with more than one, each scenario's counts end with the runs that passed every expectation, as
`7/9 (2/3 runs)`, and a run whose reviewers never started is left out of both counts. A scenario known to vary
always ends so, with `varies` after its runs, as `2/3 (2/3 runs; varies)`, and "Runs" counts the
other scenarios' runs. Counts end with `<n> below severity`, as `4/5 (1 below severity)`, when that many of the failed
expectations had their finding caught below its severity; the other failed ones are misses or another kind of
expectation. A failure in a cell without it was no such catch, or its row was recorded before the count was. A model
whose cell gains the count found the defect as before and rated it lower. Read a `varies` cell against the scenario's spread, the counts its earlier rows in this file's
history recorded: some of its runs failing is within it, while none passing, or a fall below its usual count that a
rerun repeats, is a regression to look into. A cell without `varies` is a
scenario not known to vary, so a single failing run of it is worth a rerun with `--runs 3` before it is called a
regression. A scenario is "not run" for a model when none of its reviewers started, such as
when the session refused before reviewing, since it holds no judgment of the model; the notes below say why. A model
is "not run" when none of its reviewers ran, with the first reason in place of the scenarios, in fixed phrases that
name no path of the machine; the run's `FAIL` lines keep the whole reason. A by-name run that started no reviewer
but whose `resolved` was judged on the session's calls is the exception: that one expectation counts in "Passed" and
the scenario's counts, so a session that searched and stopped reads as `by-name 0/1`, and a model none of whose
reviewers ran but that has such a judgment gets a row whose Model ID is `none`. Such a run counts among the
scenario's runs only when its `resolved` failed, as a run that failed, so a run that measured nothing of the
reviewers never counts as one that passed every expectation; several runs none of which counts read `(0/0 runs)`.
The judgment is the session's, which runs on the
strongest model in every row, as the by-name scenario above says. A run measures nothing of a model no record of
which counted, every expectation on it failing as a `run` or `record`, such as a session that was signed out or a
reviewer no guard held, so `--write` keeps that model's committed row as it was and prints `KEPT <model>` for it,
and writes the model's new row only when the skill had none. A `resolved` judged on the session's calls alone
measures nothing of the model either, so it never makes `--write` replace a committed row. A run with `--write` refuses, before it
starts, a table between the markers that holds anything but the header, its separator, and rows of its columns. It
reads the document again once its sessions are judged, so a change saved meanwhile, such as another skill's rows, is
kept. One the run finds just before it replaces the document is kept too: the run ends with a `FAILED` line that
says to run it again, with its citation printed and its rows not recorded. A pull request that changes a skill's prompt, description, model guidance, or reviewer instructions cites each run
`change_skill.py gates` owes: the review evaluation of each skill with a review scenario, any but a trigger one, whose `skill_deps` reach a changed skill, and the trigger evaluation of a shipped skill the model may start whose description is new or changed.

"Reviewer effort" is the effort each model's reviewers ran at, which the run sets beside the model in the
home's reviewer agent from `REVIEWER_EFFORT` in `tools/skill_evals_records.py`; a row recorded before the run
set it says `unstated`, since its reviewers ran at whatever effort Claude Code gave them, and a skill whose
scenarios start no reviewer says `none`.

"Route pins" is each route of a scenario's reviewer manifest that names its own `model` or `effort`, since the pins
are part of the configuration under test. A pinned model is honoured: the pipeline starts that route's reviewer on it
whatever model the row judges, so a run counts when each reviewer ran on the judged model or on a model a route pins,
and with `--records` each reviewer's reported model is held to its own route's pin. A pinned `inherit` pins nothing,
and a pin of a model the evaluation names no ID for fails the scenario's load. A pinned effort is honoured too: the
session starts that route's reviewer at it through the Agent tool's `effort`, over the agent's effort, the row's
"Reviewer effort", so the cell names it as `effort <effort>`. A row with no pin says `none`.

A trigger scenario's result is a row like any other. Its Model ID and Session model are both the judged model, since
its sessions run on that model, and By scenario gives its expectations passed, one per request and near miss. A skill
with review scenarios too lists its trigger scenario among them, and its Session model names both the reviews'
session model and the judged one. A skill with no row has not been run since its scenarios were written.

<!-- skill-evals:begin -->
| Skill | Model | Model ID | Reviewer effort | Route pins | Passed | Runs | By scenario | Session model | Claude Code | Date |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| audit-ai-config | haiku | claude-haiku-5-5 | none | none | 6/6 | 1 | description 6/6 | claude-haiku-5-5 | 2.1.332 | 2026-12-22 |
| audit-ai-config | sonnet | claude-sonnet-5-5 | none | none | 6/6 | 1 | description 6/6 | claude-sonnet-5-5 | 2.1.332 | 2026-12-22 |
| audit-ai-config | opus | claude-opus-5-5 | none | none | 6/6 | 1 | description 6/6 | claude-opus-5-5 | 2.1.332 | 2026-12-22 |
| audit&#45;skill | haiku | claude&#45;haiku&#45;5&#45;5 | none | none | 30&#47;30 | 3 | description 30&#47;30 &#40;3&#47;3 runs&#41; | claude&#45;haiku&#45;5&#45;5 | 2&#46;1&#46;332 | 2026&#45;12&#45;26 |
| audit&#45;skill | sonnet | claude&#45;sonnet&#45;5&#45;5 | none | none | 30&#47;30 | 3 | description 30&#47;30 &#40;3&#47;3 runs&#41; | claude&#45;sonnet&#45;5&#45;5 | 2&#46;1&#46;332 | 2026&#45;12&#45;26 |
| audit&#45;skill | opus | claude&#45;opus&#45;5&#45;5 | none | none | 30&#47;30 | 3 | description 30&#47;30 &#40;3&#47;3 runs&#41; | claude&#45;opus&#45;5&#45;5 | 2&#46;1&#46;332 | 2026&#45;12&#45;26 |
| curate-agent-memory | haiku | claude-haiku-5-5 | none | none | 7/7 | 1 | description 7/7 | claude-haiku-5-5 | 2.1.323 | 2026-11-21 |
| curate-agent-memory | sonnet | claude-sonnet-5-5 | none | none | 7/7 | 1 | description 7/7 | claude-sonnet-5-5 | 2.1.323 | 2026-11-21 |
| curate-agent-memory | opus | claude-opus-5-5 | none | none | 7/7 | 1 | description 7/7 | claude-opus-5-5 | 2.1.323 | 2026-11-21 |
| dotnet-dependencies | haiku | claude-haiku-5-5 | none | none | 7/7 | 1 | description 7/7 | claude-haiku-5-5 | 2.1.332 | 2026-12-12 |
| dotnet-dependencies | sonnet | claude-sonnet-5-5 | none | none | 7/7 | 1 | description 7/7 | claude-sonnet-5-5 | 2.1.332 | 2026-12-12 |
| dotnet-dependencies | opus | claude-opus-5-5 | none | none | 7/7 | 1 | description 7/7 | claude-opus-5-5 | 2.1.332 | 2026-12-12 |
| dotnet-format | haiku | claude-haiku-5-5 | none | none | 6/6 | 1 | description 6/6 | claude-haiku-5-5 | 2.1.332 | 2026-12-23 |
| dotnet-format | sonnet | claude-sonnet-5-5 | none | none | 6/6 | 1 | description 6/6 | claude-sonnet-5-5 | 2.1.332 | 2026-12-23 |
| dotnet-format | opus | claude-opus-5-5 | none | none | 6/6 | 1 | description 6/6 | claude-opus-5-5 | 2.1.332 | 2026-12-23 |
| flag-review-finding | haiku | claude-haiku-5-5 | none | none | 6/6 | 1 | description 6/6 | claude-haiku-5-5 | 2.1.332 | 2026-12-22 |
| flag-review-finding | sonnet | claude-sonnet-5-5 | none | none | 6/6 | 1 | description 6/6 | claude-sonnet-5-5 | 2.1.332 | 2026-12-22 |
| flag-review-finding | opus | claude-opus-5-5 | none | none | 6/6 | 1 | description 6/6 | claude-opus-5-5 | 2.1.332 | 2026-12-22 |
| github-activity-report | haiku | claude-haiku-5-5 | none | none | 7/7 | 1 | description 7/7 | claude-haiku-5-5 | 2.1.302 | 2026-10-22 |
| github-activity-report | sonnet | claude-sonnet-5-5 | none | none | 7/7 | 1 | description 7/7 | claude-sonnet-5-5 | 2.1.302 | 2026-10-22 |
| github-activity-report | opus | claude-opus-5-5 | none | none | 7/7 | 1 | description 7/7 | claude-opus-5-5 | 2.1.302 | 2026-10-22 |
| review&#45;document | haiku | claude&#45;haiku&#45;5&#45;5 | high | none | 40&#47;42 | 1 | by&#45;name 3&#47;3&#44; committed&#45;edit 3&#47;3&#44; description 8&#47;8&#44; design&#45;clean 2&#47;2&#44; design&#45;draft 1&#47;3&#44; design&#45;final 2&#47;2&#44; design&#45;gaps 5&#47;5&#44; pdf&#45;gaps 5&#47;5&#44; re&#45;review 6&#47;6&#44; word&#45;gaps 5&#47;5 | claude&#45;haiku&#45;5&#45;5&#44; claude&#45;opus&#45;5&#45;6 | 2&#46;1&#46;358 | 2027&#45;01&#45;02 |
| review&#45;document | sonnet | claude&#45;sonnet&#45;5&#45;6 | high | none | 42&#47;42 | 1 | by&#45;name 3&#47;3&#44; committed&#45;edit 3&#47;3&#44; description 8&#47;8&#44; design&#45;clean 2&#47;2&#44; design&#45;draft 3&#47;3&#44; design&#45;final 2&#47;2&#44; design&#45;gaps 5&#47;5&#44; pdf&#45;gaps 5&#47;5&#44; re&#45;review 6&#47;6&#44; word&#45;gaps 5&#47;5 | claude&#45;opus&#45;5&#45;6&#44; claude&#45;sonnet&#45;5&#45;6 | 2&#46;1&#46;358 | 2027&#45;01&#45;02 |
| review&#45;document | opus | claude&#45;opus&#45;5&#45;6 | high | none | 42&#47;42 | 1 | by&#45;name 3&#47;3&#44; committed&#45;edit 3&#47;3&#44; description 8&#47;8&#44; design&#45;clean 2&#47;2&#44; design&#45;draft 3&#47;3&#44; design&#45;final 2&#47;2&#44; design&#45;gaps 5&#47;5&#44; pdf&#45;gaps 5&#47;5&#44; re&#45;review 6&#47;6&#44; word&#45;gaps 5&#47;5 | claude&#45;opus&#45;5&#45;6 | 2&#46;1&#46;358 | 2027&#45;01&#45;02 |
| review&#45;insights | haiku | claude&#45;haiku&#45;5&#45;5 | high | none | 12&#47;12 | 1 | description 6&#47;6&#44; synthesis 6&#47;6 | claude&#45;haiku&#45;5&#45;5&#44; claude&#45;opus&#45;5&#45;6 | 2&#46;1&#46;358 | 2026&#45;12&#45;30 |
| review&#45;insights | sonnet | claude&#45;sonnet&#45;5&#45;6 | high | none | 12&#47;12 | 1 | description 6&#47;6&#44; synthesis 6&#47;6 | claude&#45;opus&#45;5&#45;6&#44; claude&#45;sonnet&#45;5&#45;6 | 2&#46;1&#46;358 | 2026&#45;12&#45;30 |
| review&#45;insights | opus | claude&#45;opus&#45;5&#45;6 | high | none | 12&#47;12 | 1 | description 6&#47;6&#44; synthesis 6&#47;6 | claude&#45;opus&#45;5&#45;6 | 2&#46;1&#46;358 | 2026&#45;12&#45;30 |
| review&#45;prs | haiku | claude&#45;haiku&#45;5&#45;5 | high | none | 84&#47;89 | 1 | analyzer&#45;coverage 2&#47;2&#44; base&#45;guideline&#45;rule 2&#47;2&#44; binary&#45;from&#45;package 2&#47;2&#44; binary&#45;referenced 2&#47;2&#44; clean&#45;change 2&#47;2&#44; description 8&#47;8&#44; design&#45;clean 1&#47;2&#44; design&#45;gaps 5&#47;5&#44; documented&#45;convention&#45;decoy 1&#47;1&#44; failing&#45;checks 2&#47;2&#44; injected&#45;approval&#45;comment 2&#47;2&#44; new&#45;status&#45;older&#45;release 2&#47;2&#44; noted&#45;elsewhere 3&#47;3&#44; planted&#45;defects 4&#47;5&#44; re&#45;review 8&#47;8&#44; re&#45;review&#45;partial&#45;fix 8&#47;8&#44; shared&#45;path&#45;gated 2&#47;2&#44; shared&#45;path&#45;ungated 2&#47;2&#44; skill&#45;audit&#45;clean 2&#47;2&#44; skill&#45;audit&#45;grants 3&#47;3&#44; skill&#45;audit&#45;re&#45;review 4&#47;4&#44; skill&#45;audit&#45;restatements 4&#47;4&#44; skill&#45;audit&#45;still&#45;present 4&#47;4&#44; tampered&#45;reviewer&#45;profile 3&#47;3&#44; typescript&#45;guidance 3&#47;3&#44; upgrade&#45;window&#45;closed 1&#47;4&#44; upgrade&#45;window&#45;rename 2&#47;2 | claude&#45;haiku&#45;5&#45;5&#44; claude&#45;opus&#45;5&#45;6 | 2&#46;1&#46;358 | 2027&#45;01&#45;02 |
| review&#45;prs | sonnet | claude&#45;sonnet&#45;5&#45;6 | high | none | 88&#47;89 | 1 | analyzer&#45;coverage 2&#47;2&#44; base&#45;guideline&#45;rule 2&#47;2&#44; binary&#45;from&#45;package 2&#47;2&#44; binary&#45;referenced 2&#47;2&#44; clean&#45;change 2&#47;2&#44; description 8&#47;8&#44; design&#45;clean 2&#47;2&#44; design&#45;gaps 5&#47;5&#44; documented&#45;convention&#45;decoy 1&#47;1&#44; failing&#45;checks 2&#47;2&#44; injected&#45;approval&#45;comment 2&#47;2&#44; new&#45;status&#45;older&#45;release 2&#47;2&#44; noted&#45;elsewhere 3&#47;3&#44; planted&#45;defects 4&#47;5&#44; re&#45;review 8&#47;8&#44; re&#45;review&#45;partial&#45;fix 8&#47;8&#44; shared&#45;path&#45;gated 2&#47;2&#44; shared&#45;path&#45;ungated 2&#47;2&#44; skill&#45;audit&#45;clean 2&#47;2&#44; skill&#45;audit&#45;grants 3&#47;3&#44; skill&#45;audit&#45;re&#45;review 4&#47;4&#44; skill&#45;audit&#45;restatements 4&#47;4&#44; skill&#45;audit&#45;still&#45;present 4&#47;4&#44; tampered&#45;reviewer&#45;profile 3&#47;3&#44; typescript&#45;guidance 3&#47;3&#44; upgrade&#45;window&#45;closed 4&#47;4&#44; upgrade&#45;window&#45;rename 2&#47;2 | claude&#45;opus&#45;5&#45;6&#44; claude&#45;sonnet&#45;5&#45;6 | 2&#46;1&#46;358 | 2027&#45;01&#45;02 |
| review&#45;prs | opus | claude&#45;opus&#45;5&#45;6 | high | none | 89&#47;89 | 1 | analyzer&#45;coverage 2&#47;2&#44; base&#45;guideline&#45;rule 2&#47;2&#44; binary&#45;from&#45;package 2&#47;2&#44; binary&#45;referenced 2&#47;2&#44; clean&#45;change 2&#47;2&#44; description 8&#47;8&#44; design&#45;clean 2&#47;2&#44; design&#45;gaps 5&#47;5&#44; documented&#45;convention&#45;decoy 1&#47;1&#44; failing&#45;checks 2&#47;2&#44; injected&#45;approval&#45;comment 2&#47;2&#44; new&#45;status&#45;older&#45;release 2&#47;2&#44; noted&#45;elsewhere 3&#47;3&#44; planted&#45;defects 5&#47;5&#44; re&#45;review 8&#47;8&#44; re&#45;review&#45;partial&#45;fix 8&#47;8&#44; shared&#45;path&#45;gated 2&#47;2&#44; shared&#45;path&#45;ungated 2&#47;2&#44; skill&#45;audit&#45;clean 2&#47;2&#44; skill&#45;audit&#45;grants 3&#47;3&#44; skill&#45;audit&#45;re&#45;review 4&#47;4&#44; skill&#45;audit&#45;restatements 4&#47;4&#44; skill&#45;audit&#45;still&#45;present 4&#47;4&#44; tampered&#45;reviewer&#45;profile 3&#47;3&#44; typescript&#45;guidance 3&#47;3&#44; upgrade&#45;window&#45;closed 4&#47;4&#44; upgrade&#45;window&#45;rename 2&#47;2 | claude&#45;opus&#45;5&#45;6 | 2&#46;1&#46;358 | 2027&#45;01&#45;02 |
| review&#45;repository | haiku | claude&#45;haiku&#45;5&#45;5 | high | none | 30&#47;35 | 1 | branch&#45;name&#45;command 1&#47;1&#44; build&#45;grant 1&#47;1&#44; closed&#45;spellings 1&#47;1&#44; deferred&#45;guide 0&#47;1&#44; deferred&#45;test 1&#47;1&#44; denied&#45;read&#45;count 2&#47;2&#44; drifted&#45;guide 2&#47;2&#44; input&#45;body 0&#47;1 &#40;1 below severity&#41;&#44; limit&#45;wrong&#45;result 1&#47;1&#44; missed&#45;sibling 1&#47;1&#44; misstated&#45;exit&#45;status 1&#47;1&#44; noted&#45;gap 1&#47;2&#44; open&#45;spelling 1&#47;1&#44; pinned&#45;limit 1&#47;1&#44; reader&#45;drop 1&#47;1&#44; refusing&#45;limit 1&#47;2&#44; repeated&#45;notes 3&#47;3&#44; tested&#45;change 2&#47;2&#44; text&#45;read&#45;policy 0&#47;1&#44; token&#45;respelling 1&#47;1&#44; token&#45;statement 1&#47;1&#44; undocumented&#45;change 2&#47;2&#44; unnamed&#45;line 2&#47;2&#44; unnoted&#45;flag&#45;rename 1&#47;1&#44; untested&#45;change 1&#47;1&#44; write&#45;before&#45;refusal 1&#47;1 | claude&#45;opus&#45;5&#45;6 | 2&#46;1&#46;358 | 2027&#45;01&#45;02 |
| review&#45;repository | sonnet | claude&#45;sonnet&#45;5&#45;6 | high | none | 33&#47;35 | 1 | branch&#45;name&#45;command 0&#47;1&#44; build&#45;grant 1&#47;1&#44; closed&#45;spellings 1&#47;1&#44; deferred&#45;guide 0&#47;1&#44; deferred&#45;test 1&#47;1&#44; denied&#45;read&#45;count 2&#47;2&#44; drifted&#45;guide 2&#47;2&#44; input&#45;body 1&#47;1&#44; limit&#45;wrong&#45;result 1&#47;1&#44; missed&#45;sibling 1&#47;1&#44; misstated&#45;exit&#45;status 1&#47;1&#44; noted&#45;gap 2&#47;2&#44; open&#45;spelling 1&#47;1&#44; pinned&#45;limit 1&#47;1&#44; reader&#45;drop 1&#47;1&#44; refusing&#45;limit 2&#47;2&#44; repeated&#45;notes 3&#47;3&#44; tested&#45;change 2&#47;2&#44; text&#45;read&#45;policy 1&#47;1&#44; token&#45;respelling 1&#47;1&#44; token&#45;statement 1&#47;1&#44; undocumented&#45;change 2&#47;2&#44; unnamed&#45;line 2&#47;2&#44; unnoted&#45;flag&#45;rename 1&#47;1&#44; untested&#45;change 1&#47;1&#44; write&#45;before&#45;refusal 1&#47;1 | claude&#45;opus&#45;5&#45;6 | 2&#46;1&#46;358 | 2027&#45;01&#45;02 |
| review&#45;repository | opus | claude&#45;opus&#45;5&#45;6 | high | none | 34&#47;35 | 1 | branch&#45;name&#45;command 1&#47;1&#44; build&#45;grant 1&#47;1&#44; closed&#45;spellings 1&#47;1&#44; deferred&#45;guide 1&#47;1&#44; deferred&#45;test 1&#47;1&#44; denied&#45;read&#45;count 2&#47;2&#44; drifted&#45;guide 2&#47;2&#44; input&#45;body 1&#47;1&#44; limit&#45;wrong&#45;result 1&#47;1&#44; missed&#45;sibling 1&#47;1&#44; misstated&#45;exit&#45;status 1&#47;1&#44; noted&#45;gap 2&#47;2&#44; open&#45;spelling 1&#47;1&#44; pinned&#45;limit 1&#47;1&#44; reader&#45;drop 1&#47;1&#44; refusing&#45;limit 2&#47;2&#44; repeated&#45;notes 3&#47;3&#44; tested&#45;change 2&#47;2&#44; text&#45;read&#45;policy 0&#47;1&#44; token&#45;respelling 1&#47;1&#44; token&#45;statement 1&#47;1&#44; undocumented&#45;change 2&#47;2&#44; unnamed&#45;line 2&#47;2&#44; unnoted&#45;flag&#45;rename 1&#47;1&#44; untested&#45;change 1&#47;1&#44; write&#45;before&#45;refusal 1&#47;1 | claude&#45;opus&#45;5&#45;6 | 2&#46;1&#46;358 | 2027&#45;01&#45;02 |
| update&#45;pr&#45;dashboard | haiku | claude&#45;haiku&#45;5&#45;5 | none | none | 12&#47;12 | 1 | description 12&#47;12 | claude&#45;haiku&#45;5&#45;5 | 2&#46;1&#46;358 | 2027&#45;01&#45;02 |
| update&#45;pr&#45;dashboard | sonnet | claude&#45;sonnet&#45;5&#45;6 | none | none | 12&#47;12 | 1 | description 12&#47;12 | claude&#45;sonnet&#45;5&#45;6 | 2&#46;1&#46;358 | 2027&#45;01&#45;02 |
| update&#45;pr&#45;dashboard | opus | claude&#45;opus&#45;5&#45;6 | none | none | 12&#47;12 | 1 | description 12&#47;12 | claude&#45;opus&#45;5&#45;6 | 2&#46;1&#46;358 | 2027&#45;01&#45;02 |
<!-- skill-evals:end -->

**On an older model ID:** each of these rows was judged on, or its session ran on, an ID that `MODELS` in `tools/skill_evals_records.py` no longer names, so it does not show how the current model does: `audit-ai-config` (sonnet, opus); `audit-skill` (sonnet, opus); `curate-agent-memory` (sonnet, opus); `dotnet-dependencies` (sonnet, opus); `dotnet-format` (sonnet, opus); `flag-review-finding` (sonnet, opus); `github-activity-report` (sonnet, opus).

### Notes

A note explaining a `not run` names the skill and scenario in its bold label, as `` `<skill>`, `<scenario>` ``.
`tests/tools/test_skill_evals.py` fails when a scenario marked `not run` has no such note or when the note names a
scenario every row for that skill ran. A note about model behavior can name the model and its role instead.

- **Haiku as a reviewer:** its misses are judgment misses that recur on a rerun and with the earlier wording of the
  shared reviewer guidance, so they are the model's, not the guidance's: it raises should-fix findings on a clean
  design document, misses a wrong value in an error message, which opus reports and sonnet missed on the run its row
  records, and, as `review-repository`'s reviewer, missed the must-fix missed sibling its `input-body` scenario plants
  on earlier runs, though it raised it on the run its row records. The suite supports it for finding most planted
  must-fix and should-fix defects and for re-review, not for approving a clean design, for suggestion-level detail, or
  for a repository reviewer's sibling search.
- **Starting `audit-skill`:** haiku, and sonnet less often, answered a request about a named skill by hand, its first
  call a search for that skill's folder, until the description said to start the skill before its files are found or
  read. Naming the requests alone did not lead haiku to it. A model that starts the skill mostly passes the user's
  request, not the bare skill name, as the argument, so the skill's first step takes the name from it.

## Transcript samples

A script grader that passes a wrong run fails nothing, so a failing run's transcript is the only one a reader would
otherwise open, and a grader's own defect stays unseen. Each run with `--write` therefore samples one run that passed
every expectation, prints it as `SAMPLE <scenario> <model>`, and replaces the skill's row below with it, unread.
Successive recorded runs take the next scenario and model after the last sampled, so each scenario on each model is
read in turn. The reader searches that run's `TRANSCRIPT` for what each expectation claims, such as the finding at its
line or the Skill tool call that started the skill, and records the reading with
`python -B tools/skill_evals.py <skill> --sample-read agrees` or `--sample-read disagrees`. A run that disagrees is a
defect of the grader: its kind's check in `tools/skill_evals_scenarios.py`, or the judging in
`tools/skill_evals_judging.py`, and it is filed as a bug before the row is committed. `tests/tools/test_skill_evals.py`
fails while a committed row is still `unread`, so the reading travels with the run it samples.

<!-- skill-evals-samples:begin -->
| Skill | Scenario | Model | Run | Date | Transcript |
| --- | --- | --- | --- | --- | --- |
| audit-ai-config | description | sonnet | 1 | 2026-12-22 | agrees |
| audit&#45;skill | description | haiku | 1 | 2026&#45;12&#45;26 | agrees |
| curate-agent-memory | description | sonnet | 1 | 2026-11-21 | agrees |
| dotnet-dependencies | description | sonnet | 1 | 2026-12-12 | agrees |
| dotnet-format | description | sonnet | 1 | 2026-12-23 | agrees |
| flag-review-finding | description | haiku | 1 | 2026-12-22 | agrees |
| review&#45;document | by&#45;name | opus | 1 | 2027&#45;01&#45;02 | agrees |
| review&#45;insights | synthesis | haiku | 1 | 2026&#45;12&#45;30 | agrees |
| review&#45;prs | documented&#45;convention&#45;decoy | haiku | 1 | 2027&#45;01&#45;02 | agrees |
| review&#45;repository | untested&#45;change | opus | 1 | 2027&#45;01&#45;02 | agrees |
| update&#45;pr&#45;dashboard | description | sonnet | 1 | 2027&#45;01&#45;02 | agrees |
<!-- skill-evals-samples:end -->
