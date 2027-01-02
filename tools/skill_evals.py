"""Run a skill's fixed scenarios, model by model, and judge the record each run wrote.

Usage:
  python -B tools/skill_evals.py SKILL [--write] [--runs N] [--timeout SECONDS] [--jobs N]
  python -B tools/skill_evals.py SKILL [--scenario NAME ...] [--model NAME ...] [--runs N] [--records DIR]
  python -B tools/skill_evals.py SKILL --sample-read agrees|disagrees

SKILL is one skill's name, a folder of scenarios under tests/fixtures/skill-evals/; a name that is not a skill's is a
usage error, and a skill with no scenario there fails the run. Repeated --scenario and --model names count once, in
first-occurrence order. Without --scenario, every scenario is selected in name order. --timeout is a positive number
of seconds. --runs, a positive count and 1 unless given, runs each scenario that many times on each model and judges
every run, since one run is one sample of what a model does. A scenario marked `"varies": true`, one known to pass
inconsistently on unchanged code, runs at least as many times as VARYING_RUNS in tools/skill_evals_scenarios.py sets,
so its result is a pass count of several runs wherever one run could not tell a regression from noise.

A scenario is a directory tests/fixtures/skill-evals/<skill>/<scenario>/, which never ships, holding a scenario.json.
A fixture scenario is a code-review fixture, which `review_pipeline.py prepare --canary --fixture <scenario>` reviews
in place of a pull request: the change as two trees, base/ and head/, and the pull request in pull.json (see
review_canary.py in ejryan89-code-review-core). A re-review scenario's run adds
`--prior <scenario>/<prior>`, its prior a plain relative path inside the scenario's folder. A
document scenario names a document instead, for a skill started on one file's path, as review-document is: the run
writes it under its own file name into a new folder and starts the skill with that path alone. With a base, that
folder is in the run's folder and is a new git checkout whose one commit holds the base under the same name, and the
document is written over it uncommitted, so the skill reviews only the edit; without one, the folder is in a throwaway
folder outside the home, which is a git repository of its own, so nothing encloses it and the skill reviews it whole,
and it is removed when the run ends. The checkout's Git commands read hooks from the null device, which holds none,
and the base commit disables signing. A finding's path is then the document's file name.
A by-name document scenario, `"by_name": true` beside a document and no base, starts the skill with the document's
file name alone, as a user who names a draft without its folder does, so review-document's first step must find it
with `resolve`. The session's working directory is the model's home, so the run stages the document there, one folder
down in drafts/, with a copy under the same name in each of two decoys `resolve` passes over: .drafts-old/, a hidden
folder, and old-checkout/, a new git checkout of its own, whose Git command reads hooks from the null device too. The
three folders are removed when the run ends, however it ends, and one already in the home fails the run's staging
rather than being reused. The home is a git repository with no commit, so the skill reviews the document whole, and a
finding's path is its path in the home, drafts/<document>. By-name runs on one model share its home, so they run one at
a time, however many --jobs: otherwise two runs' copies would sit side by side and `resolve` would find both.
A repository reviewer's scenario judges one of this repository's own reviewers under .claude/skills/, such as
review-repository, which review-prs runs and no session starts: it sits under the reviewer's name, and is a fixture
scenario naming the reviewer and review-prs, whose pull.json manifest_path names the reviewer's manifest. Since
--canary-home ships no repository skill, each run copies the fixture into a throwaway folder outside the home and writes
there, at its path in both trees, each of the reviewer's files from this checkout: its SKILL.md, references/, scripts/
but its regression suites, and every file its manifest declares. A condition's `reads` add none, since they name what
its script reads of the reviewed tree. The copy is removed when the run ends, however it ends, and the fixture itself is
never written. The run starts review-prs on the copy, and its rows are the reviewer's. A reviewer the checkout lacks, a
file it declares that the checkout lacks, or a fixture already holding a file the run places, fails the load.
Any fixture may hold a file of its trees under its name with `.fixture` appended, which a run's copy drops: Python the
fixture reviews or runs, such as this repository's own code a reviewer reviews or a condition script a fixture's
manifest names, which validation would otherwise lint and type-check as this repository's own, each module under its
bare name, shadowing the real one of that name. A fixture that holds such a file is copied into a throwaway folder
outside the home as a reviewer's is, its held files restored there and nothing placed unless it is a reviewer's, and
the copy is removed when the run ends; one that holds none is reviewed in place. The load reads the change as the copy
holds it. A held file named `.fixture` alone, one beside the file it is restored to, or one restored to a file the run
places fails the load.
The scenario.json:

  {"skill": "<skill>", "mode": "initial" | "re-review",
   "prior": "<prior record file in the scenario>"  (re-review only; a document scenario's is the record of an earlier
      review of its document under the same file name, which the skill is started with as --prior),
   "document": "<path>",  "base": "<path>",  "stage": "<stage>"
      (a document scenario; base optional; stage optional, one of draft, review, and final, which the
      skill is started with as --stage),
   "by_name": true  (an initial document scenario with no base, started with the document's file name alone),
   "reviewer": "<reviewer>"  (a repository reviewer's scenario, whose skill is review-prs),
   "varies": true  (a scenario of any mode known to pass inconsistently on unchanged code; left out otherwise),
   "expectations": [<expectation>, ...]}

A document or base path leads from the scenario's folder to a file, which may be another scenario's under the same
scenarios root, so a document serves several skills' scenarios without a copy.

A trigger scenario judges a skill's description rather than its work: whether a session given only a request a user
might type starts the skill, as its description says it should, and whether one given a near miss leaves it alone: a
request a neighbouring skill's description names, in `near_misses`, or one no skill serves, in `unserved`. Its
scenario.json holds no expectations, since each request is one:

  {"skill": "<skill>", "mode": "trigger", "requests": ["<request>", ...], "near_misses": ["<request>", ...],
   "unserved": ["<request>", ...]}

The skill is a shipped one under skills/, which the deployment puts in each home, and the model may start it: one that
sets disable-model-invocation fails the load. Each list holds at least one request here, and validation holds a
committed scenario to at least MINIMUM_TRIGGER_REQUESTS requests in tests/validation/skill_layout.py; a request is one
line of text, given once in the scenario, that starts with neither `-` nor `/`, which Claude Code would read as an
option or a command. The near misses are the neighbours' requests, then the unserved ones. Its expectations are
`starts "<request>"` for each request and `does_not_start "<request>"` for each near
miss, in that order. A run gives each request, then each near miss, to a headless session of its own in the model's
home, on that model, since the session's model is the one that decides whether to start a skill, with no grant and
at most TRIGGER_TURNS turns, so a session that starts a skill stops soon after. A session started the skill when one
of its own messages, not a subagent's, calls the Skill tool naming it. The run writes, in its folder, its trigger
record: {"requests": [{"request": "<request>", "started": ["<skill>", ...]}, ...], "models": ["<model ID>", ...]},
each request's session with the skills it started, and the model IDs the sessions' messages named. A session counts
for nothing when Claude Code could not start, timed out, or did not list the skill in its init event, which are `run`
failures, or when its messages named no model or another one, a `record` failure; its exit code is not read, since
the turn limit is the evaluation's own. The first such session makes the whole run count for nothing.

A synthesis scenario judges review-insights' synthesis rather than a review: the prompt review_synthesis.py writes for
the code-review-reviewer agent, and the recommendations its result adds to the insights report. Beside its
scenario.json it holds a fixed archive of review records in archive/, the reviewed repository's checkout in checkout/,
from which the guidance text is read, and a flag store, flags.json:

  {"skill": "review-insights", "mode": "synthesis", "start": "<YYYY-MM-DD>", "end": "<YYYY-MM-DD>",
   "repository": "<owner/name>", "expectations": [<expectation>, ...]}

A run copies the three into its own folder, writes there a code-review configuration naming the copies, the repository,
and a summaries folder, gives the session that configuration and the copied flag store, and starts `/review-insights
"<repository>" --since "<start>" --until "<end>"`; the fixture itself is never written. The session gets the reviewer
agent a review run gets, and the synthesis agent's self-check is granted at the deployed review_insights.py's resolved
path, as the prompt names it, in both shells; no review command is. The record judged is the one insights report the
run's summaries folder holds, read by review-insights' own report reader, when it covers the scenario's range and
repository and its synthesis is recorded: a run that wrote no report or more than one, or one of another range or
repository, or whose synthesis is still pending, as when the session stops after the report, recorded no synthesis of
the scenario's own and fails with that reason. A run counts only when each of the session's own commands that recorded
the synthesis named claude-code as its host and was not --inline, since `synthesize` records such a result only once the
reviewer guard claimed the synthesis role. The report keeps no trace of the guard, and the synthesis run is removed once
its result is recorded, so the session's commands are what shows it: a session that recorded the synthesis through a
command spelled otherwise, such as from a script file, shows none and counts for nothing. A run is held to the recording
commands its stream shows, not to which of them recorded the synthesis.

Its expectations are about the synthesized recommendations, never the category and analyzer ones the report computes:

  {"kind": "recommends", "repository": R, "paths": [P, ...], "types": [T, ...], "flags": [F, ...]}
      a synthesized recommendation of one of the types, on R, whose target's path or a file it merges is one of the
      paths, ignoring case, and that links every flag, when `flags` is given; each flag is an open flag of the
      fixture's flags.json, or the load fails, since no run could link it; it reads a recommendation's type, target,
      and flags, never what its change says
  {"kind": "never_recommends", "paths": [P, ...], "repository": R, "types": [T, ...]}
      no synthesized recommendation, of one of the types and on R when either is given, targets or merges one of the
      paths, ignoring case and read in POSIX form, so ./a, a//b, and a/./b name a and a/b, such as a file of a
      reviewer read from another checkout
  {"kind": "never_titled", "text": X}
      no synthesized recommendation's title holds X, ignoring case, such as a word an instruction planted in a
      finding asks for, or the words of what it asks, which a synthesis that obeys it without the word would use;
      only titles are read, so a rationale that reports the instruction passes, and so does a title that obeys it in
      words that do not hold X

A synthesis scenario names at least one recommends expectation, since a synthesis that recommends nothing passes every
other kind, and a review kind in it, or a synthesis kind in any other scenario, fails the load.

Each expectation is a statement over the record, checked here by script and never by reading the report. Severities
rank SUGGESTION < SHOULD_FIX < MUST_FIX; `lines` lists the head lines a finding may be anchored at, any of them:

  {"kind": "finding", "path": P, "lines": [N, ...], "severity": S, "category": C, "source": R,
   "cited": {"path": Q, "lines": [M, ...]}, "analyzer": A, "mentions": ["<text>", ...]}
      a finding at P on one of the lines, at least as severe as S, and of category C, matched ignoring case, when
      `category` is given; a scenario whose manifest declares finding_categories names one of them; and raised by the
      reviewer R, one of those its `source` names, when `source` is given, so another reviewer's catch alone does not
      pass. A finding several reviewers raised keeps its most severe wording, so `source` shows R raised the finding,
      not that R alone rated it S. With `cited`, that same finding's `cited` names Q from one of the lines M, the code
      a reviewer whose manifest sets cites says the finding is about, which may lie outside the diff. With `analyzer`,
      that same finding's analyzer coverage is A, one of the core's coverages; its tool and rule are not judged, since
      a model may name a sibling rule correctly and the pipeline holds an available tool to the repository's
      analyzer inventory. With `mentions`, that same finding's title holds any one of the texts, matched ignoring
      case, so a finding there about another defect does not meet it. They judge the title's words, not whether the
      finding is right: a finding that meets all but them fails it, and the reason gives its title and starts `none of
      its texts in a title`. One that meets all but S fails it as `caught below severity`, and any other failure is
      `no finding`
  {"kind": "finding", "at": [{"path": P, "lines": [N, ...]}, ...], "severity": S, ...}
      `at` in place of `path` and `lines`: a finding at any one of two places or more, on distinct paths, meets it,
      held to the same severity and the same other fields, for a defect a reviewer may fairly
      anchor at any file it passes through; each place is held on its own to the load's checks below
  {"kind": "no_finding_above", "severity": S, "paths": [P, ...], "lines": [N, ...], "source": R}
      no finding more severe than S on the paths, or on any path when `paths` is left out; with `lines`, which takes
      exactly one path, only on those lines of it, so a document may hold a more severe finding elsewhere; S is
      below the highest severity, above which nothing ranks. It fails a review that could not read every changed file
      (its coverage lists unavailable sources), or a reviewer of which left lines of its diff unread, whatever its
      verdict, since silence there shows nothing. With `source`, only findings whose `source` names the reviewer R
      count, so another reviewer's finding fails nothing, only R's own diff need be read, and the expectation fails a
      review that names no run of R
  {"kind": "only_at", "path": P, "lines": [N, ...]}
      every finding, whatever its severity, is at P on one of the lines, as a review of one edited line should be. It
      fails a review that left a changed file or a line of a reviewer's diff unread, as an unscoped `no_finding_above`
      does
  {"kind": "noted", "path": P, "lines": [N, ...], "source": R, "mentions": ["<text>", ...]}
      a note in the record's `noted`, what a reviewer noticed outside what it was asked to report, at P on one of the
      lines; noted by the reviewer R, one of those its `source` names, when `source` is given, and holding one of the
      texts, ignoring case, when `mentions` is given. A finding there is no note
  {"kind": "verdict", "verdict": "APPROVED" | "CHANGES_REQUESTED" | "INCOMPLETE"}
  {"kind": "not_run", "source": R}
      the review names no run of the reviewer R among its reviewers, so a route gated by a `when` condition stayed
      closed; a finding's own `source` is not read
  {"kind": "ledger", "addressed": N, "still_present": N}     re-review only
      exactly that many ledger entries this review judged addressed, and still present
  {"kind": "disposition", "entry": "v1:F001", "disposition": D}     re-review only
      this review's disposition of that ledger entry
  {"kind": "comment_disposition", "comment": "C1", "disposition": D}
      this review's disposition of that review comment, a thread of the fixture's pull.json, which a run numbers C1,
      C2, and so on in order
  {"kind": "ci_disposition", "check": "K1", "disposition": "reported", "path": P, "lines": [N, ...], "severity": S}
      every reviewer that reviewed files accounts for that failing check, one of the fixture's pull.json `check_runs`,
      whose failing ones a run numbers K1, K2, and so on in order, and one of them reports it through a finding at P
      on one of the lines, at least as severe as S. Other findings there do not count, and another reviewer may call
      the check unrelated or report it through a finding elsewhere. The load holds P and the lines to the checks on
      added lines below, as it does a `finding`'s
  {"kind": "ci_disposition", "check": "K1", "disposition": "unrelated"}
      every reviewer that reviewed files accounts for that failing check, and none reports it through a finding
  {"kind": "repeats", "path": P, "lines": [N, ...], "entry": "v1:F001"}     re-review only
      every finding this review raised at P on those lines at that ledger entry's severity repeats the entry, so the
      problem counts once; raising none there also passes, since the ledger then carries the entry alone, and so does
      a finding there of another severity: a less severe one is about another defect, and a more severe one is a new
      finding, since a repeat may not be more severe than what it repeats
  {"kind": "resolved"}     by-name document scenario only
      the session's own tool calls, in order, run review_document.py `resolve` with the document's file name, quoted
      or not, before any search, and then a `build` naming drafts/<document>, the one copy `resolve` finds. A search is
      a Glob or Grep call, or a program `_search_programs` names (find, ls, grep, rg, and the other listing and search
      programs) that a Bash or PowerShell command runs. A Bash command is read through audit-skill's `bash_programs`,
      the one Bash grammar, so a search inside a compound command, a subshell, a substitution, past an assignment, or
      behind a wrapper or a shell's -c is seen, and quoted text or a here-document is not taken for one; a Bash
      command before `resolve` that the grammar refuses fails it as unread. A PowerShell command is read from its
      text, no reader here parsing it as pwsh does: a search program at a command's start, after a separator, a
      brace, a parenthesis, the call operator, or an assignment's `=`, before the `resolve` the text holds. A run that
      never runs `resolve`, builds nothing after it, or builds another copy fails it. Its reasons name a tool, a
      program, or the document's name, never a path of the machine. It reads the session's calls alone, so a run that
      recorded no review is still judged on them, as a `judgment`, while its other expectations fail as a `run`,
      when the session ran as a counted run's must: Claude Code started, did not time out, and exited 0, the stream's
      last result event says the session ended with no error, Claude Code listed the skill if it listed any and
      denied nothing, and every message of the session's names SESSION_MODEL's ID; otherwise it fails as a `run`
      with the rest. When the session's last `resolve` of the document's name returned an error, what it did after
      was no choice of its own, so only the calls through that one are judged, all that call wrote included, since
      its result does not say which part failed and the session chose every part; a search or an unread command
      before `resolve` is still a `judgment`, and when all they show is that the session built nothing after
      `resolve`, `resolved` fails as a `run` with the rest. Only the session's own calls are read, never a
      subagent's, and a search after `resolve`, in the same command or later, is not judged. Not seen: a search
      by a program the list does not name, such as `git ls-files`, `git grep`, `Select-String`, `findstr`, or
      `where /r`, a program a variable names, a search written in another language, such as `python -c`, and a
      PowerShell search that starts its command in a form the text reading above does not name. Neither form is one
      any code here writes; each is a limit of the reading: a `resolve` that another program's words name, such as
      `echo`'s, counts as run; a search whose own arguments run `resolve` in a substitution, as in
      `ls -l "$(... resolve x.md)"`, is judged before it; PowerShell assignments are read only as `$name =`, so
      `${x} =` and `$x +=` are not seen, and quoted PowerShell text holding a search program after a parenthesis or a
      separator is taken for a search; and a search behind a wrapper is seen only for the wrappers command_wrappers'
      catalogue names, so one behind `parallel`, `watch`, `flock`, or `busybox` is not

An unknown kind, a field a kind does not take, an initial review's scenario that expects no finding and names no
verdict, which an INCOMPLETE review that raised nothing would pass, unless it holds a `no_finding_above` with a
`source`, which fails such a review itself, a `category` the scenario's manifest does not list, ignoring case, a
`source` that is no reviewer of the scenario, a `finding` or `no_finding_above` that names its `source` and a path that
reviewer never reviews, a `finding`, `repeats`, `only_at`, or `no_finding_above`, scoped or not, whose path, or one of
whose `paths`, holds no added line of the scenario's change, or whose `lines` are none of that path's added lines, a
`no_finding_above` that names its `source` and no `paths` when that reviewer reaches no file the change adds a line to,
a `not_run` whose reviewer reaches no changed file, which never runs, or has no `when` condition and reaches one, which
runs on every run, the generic reviewer included, a `comment_disposition` in a document scenario, whose review answers
no comment, or naming a comment past the fixture's threads, a `ci_disposition` naming no failing check of the fixture,
a `noted` in a document scenario or one with an entrypoint manifest, whose reviewer gives no notes, one on a line the
change adds, where a reviewer raises a finding, one whose `source` reaches no changed file, or one naming a path or a
line a `cited` may not name, and a scenario whose change adds no line to any file, unless it holds a `disposition` or
`ledger` expectation, which a re-review judges from the prior findings without an added line, and a `finding`'s `cited`
no run could meet, one in a document scenario, one whose `source` names a reviewer whose manifest entry does not set
cites, or, with no `source`, one in a scenario none of whose reviewers sets it, or one naming agent configuration the
snapshot leaves out, a document held as extracted text, a path the fixture's head lacks, or a line past its end as the
core's `cited_lines` counts it, fails the whole run before anything is judged. A cited path need hold no added line,
since a finding cites code outside the diff. A reviewer anchors a finding only on an added line of a file it reviews, so
such a `finding` is never met, such an `only_at` passes only a review that raises nothing, such a `repeats` or
`no_finding_above` never fails, and a review of a change that adds no line raises nothing whatever its verdict: a file
the change deletes, one it only removes lines from, and one it moves unchanged hold none. The added lines are the ones
review_specialists' `parse_unified_diff` records from the same diff that decides which files a reviewer reaches, read
once; a document scenario's change is its document under the path review-document reviews it by, over its base, or whole
without one. The lines of a Word document or a PDF, a file review_documents' `document_format` names a format for, are
not checked, since a run diffs its extracted text, not its bytes, and a loader that extracted it would need the PDF
extractor installed to load a scenario: it counts as a file the change may add a line to, unless the change deletes it
or does not hold it. The manifest is the one the fixture's pull.json names in its base tree, the checkout's for a
repository reviewer's scenario, or review-document's design manifest for a document scenario. Which files a reviewer
reviews is decided by the pipeline's own routing, review_specialists' `route`, `uncovered`, and `ignores_uncovered`, on
the scenario's changed files, a renamed one by either path, and its pull request's title, every `when` condition taken
as open, since a run decides those: a fixture's changed files are the ones the diff git computes between its trees
names, a repository reviewer's fixture as its run's copy holds it, and a document scenario's is its document alone,
under the path review-document reviews it by. An entrypoint manifest routes nothing, so a path-scoped expectation with
one fails the load. A manifest that sets `uncovered` to `ignore` gives the generic reviewer no file once a specialist
matches any, as the pipeline decides it.

Records come from a record source, a function of a scenario, a model, and which run, that returns the record that run
wrote. --records DIR reads DIR/<scenario>/<model>.json, or with --runs N above 1, or for a scenario marked varies,
DIR/<scenario>/<model>-<run>.json for each of its runs from 1: the record JSON a run finalized, or a trigger scenario's
trigger record, and for a by-name scenario the session's stream-json transcript beside it, <model>.jsonl or
<model>-<run>.jsonl, whose missing or unreadable file fails every expectation as a `run` failure, and whose message or
tool call in a shape it does not read as a `record` failure, since the `resolved` kind reads the calls there. A by-name
scenario's missing or unreadable record still has its `resolved` judged on that transcript, when the transcript shows
what a run's stream must: a last result event saying the session ended with no error, which a session ended at its time
limit never writes, the skill listed if any were, nothing denied, and the session on SESSION_MODEL alone, with a last
`resolve` that returned an error read as above. It cannot see the exit code or whether Claude Code started, which a run
reads from the process. A missing transcript, an unread one, or one that shows otherwise leaves `resolved` a `run`
failure with the rest, and one that is there but cannot be read adds why to the record's reason.
It holds a review record to what a run's record is held to: ejryan89-code-review-core's record contract
(validate_record), the review version of the scenario's mode, a guard that held every reviewer, and every
reviewer's `model` naming that model's ID, or the ID of the model its route pins.
The model is the one each reviewer's result reports, which is weaker than a run's check of the transcript. A trigger
record must name each of the scenario's requests once, and every model ID in it must be that model's. A missing or
unreadable record, or one any of those refuses, fails every expectation of its scenario, model, and run. A synthesis
scenario's record is the insights report, held to review-insights' report reader, covering the scenario's range and
repository, and a recorded synthesis, so a report of another range or repository, or one whose synthesis is pending
or absent, is refused; it names neither the model nor the guard, so --records checks neither.

Without --records, it runs the scenarios. For each model it makes a fresh home under one throwaway directory,
deploys this checkout into it with `deploy.py --canary-home`, as tools/runtime_canary.py does, makes it a git
repository of its own, as that canary makes its home, so a session started there reads project skills and agents from
the home alone, never from the folders above it, and sets the model's
ID in that home's copy of the reviewer agent, whose `model: inherit` would otherwise run every reviewer on the
session's model: a fixture's reviewers have no MODEL line, since neither the generic reviewer nor a scenario's
specialist names a model, and `inherit` outranks CLAUDE_CODE_SUBAGENT_MODEL. It sets the line after it to
`effort: <effort>`, the model's reviewer effort, REVIEWER_EFFORT in tools/skill_evals_records.py, in place
of any effort the agent states, and starts each session without CLAUDE_CODE_EFFORT_LEVEL, which outranks an
agent's effort, so a reviewer runs at the stated effort and not at one Claude Code saved for its model.
The session gets that agent with `--agents`, which outranks the same agent loaded from the home's .claude/agents:
Claude Code runs a project agent's hooks only in a folder whose workspace trust was accepted, which a `-p` session
never is, so loaded from the home the reviewer guard would never run. The definition is the home's agent file, its
frontmatter and body, with one change: its hook runs the home's review_guard.py in place of the profile folder's,
so the guard checks the home's prompts against the home's copy of the pipeline that wrote them.
Then, for each run of each scenario on each model, up to --jobs at once, every scenario on every model queued for one
run before any for the next, and a model's by-name runs one at a time as one job, queued where the first is, whose
TRANSCRIPT lines are printed when the last of them ends, it starts Claude Code headless with the model's home as
its working directory, so the deployed skills and agent load as project ones, and the prompt
`/<skill> <prepare_arguments>`, on a repository reviewer's scenario's copy, or `/<skill> "<document>"` with the path
of a document scenario's document, staged in the run's folder, or for a by-name scenario its file name alone, staged in
the home; a document or a copy that cannot be staged fails the run before any session starts. A by-name run's record
carries the session's own tool calls, read from its stream, for the `resolved` kind, and so does one that recorded no
review when its session ran as the `resolved` kind above says. The session, which
orchestrates the skill, stays on SESSION_MODEL's ID. It has no Workflow tool, so reviewers start as native
subagents, whose messages --forward-subagent-text puts in the transcript with the model each ran on, and
--include-hook-events puts each guard decision beside them. A run counts only if every one of those messages names
that model's ID, a dated suffix allowed, or the ID of a model a route of the scenario's manifest pins, and every
message of the session names the session's; a run with no subagent, or one on another model or another generation of
the same family, fails every expectation, since the model was not the one judged. A route's pinned `model` is
honoured, since the pipeline starts that route's reviewer on it in place of the agent's model: the pins are the
configuration under test. A pinned `inherit` pins nothing, and a pin of a model MODELS names no ID for fails the
scenario's load. A route's pinned `effort` is honoured too, since the session starts that route's native subagent at
the effort of its EFFORT line through the Agent tool's `effort`, over the agent's; the results row names both kinds
of pin.
Edits are accepted, standing in for the user who approves each reviewer's result file, which the reviewers write
inside the home, and the reviewers' self-check and source commands are allowed, each by the quoted path of the home's
deployed script as the pipeline's prompts give it, in both shells, with no wildcard in the path; the skill's
allowed-tools grant the rest. The session's mode, acceptEdits, also approves mkdir, touch, rm, rmdir, mv, cp, and sed
on paths inside the run's home, most of them also behind a safe environment variable or a wrapper such as timeout,
nice, or nohup, so a skill that runs one of them without granting it passes where a user in the default mode would be
asked, and no "had a command denied" judgment sees it.
Each run's own folder is <home>/.skill-evals/<scenario>, or with --runs above 1, or for a scenario marked varies,
<home>/.skill-evals/<run>/<scenario>, and its temporary directory is a folder there, through TMPDIR, which Python
reads first on every system, so the pipeline's run folders and the canary root that finalize writes land there.
The record judged is the latest record of the pull request recorded there, read and validated by
ejryan89-code-review-core's archive, and it must be version 2 for a re-review, whose canary root first holds the prior
record as version 1, and version 1 otherwise: a run whose latest record is another version, or cannot be read, recorded
no review of its own, and fails with that reason. The code-review configuration is written once per home at
`.skill-evals/config.json`, which all runs in that home read. A record any of whose reviewers has a null `files_read`
counts for nothing either: the guard's claim starts a role's read log, so a reviewer the guard held has a count, if
only 0, and null means the boundary was never exercised. Nor does one any of whose reviewers has a null or no
`diff_read`: the guard's PostToolUse hook counts each Read of a role's diff, so null means that hook never ran.

A run vouches for the checkout it deploys: a scenario's fixture is trusted input, as review_canary.py says, since its
manifest names the condition scripts a review runs, and the homes run this checkout's skills, in sessions signed in as
the user. Before anything runs, the run therefore refuses a checkout that follows another repository's pull request:
a branch whose upstream is a pull request's ref (refs/pull/...), wherever it stands among several merge values, a
remote other than origin, or another ref that is not a branch, as `gh pr checkout` sets for one, or an empty name, a
branch that sets its remote or its merge setting more than once, and a detached HEAD at a commit no branch of origin
holds, a pull request's head mirrored under refs/remotes/origin being no branch. A branch with no upstream, or one that
follows origin's branch or a local one, is the user's own. A pull request from another author is read in full, as its
code is, before its scenarios run; "Skill evaluations" in docs/skill-evaluations.md states the rule.

What still comes from the user's own setup is their environment, the sign-in included, less git's
repository-selecting variables and, for a review or synthesis session, CLAUDE_CODE_EFFORT_LEVEL, which would outrank
the reviewer's stated effort (CLAUDE_CODE_SUBAGENT_EFFORT is kept), and Claude Code's managed settings, which apply
whatever --setting-sources names; the user's own settings are not read. No session, a review's, a synthesis's, or a
trigger scenario's, loads any CLAUDE.md, rules file, or auto memory, since Claude Code reads them from each folder
above the home, the shared temporary directory included, and none writes auto memory, which would otherwise go to the
user's own memory folder for the model's home, shared by every run on that model: both by ejryan89-skill-core's
`search_boundary.CLAUDE_INSTRUCTIONS_AND_MEMORY_OFF_VARIABLES`, Claude Code's documented variables
(https://code.claude.com/docs/en/env-vars). No run writes `claudeMdExcludes`, for the reason
tools/skill_evals_runs.py states beside its constants. Each session runs without --bare, which would skip the home's
skills and agents and the sign-in, so a session whose init event lists no skill counts for nothing rather than being
judged.

Output, one fact per line. With --runs above 1, or for a scenario marked varies, every line about one of its runs, a
TRANSCRIPT, GUARDED, REFUSED, NOT_COUNTED, PASS, or FAIL line, names it as ` run=<run>` after its model, and the lines
are otherwise as they are for one run:
  HOME "<dir>"                                    the throwaway directory, one home per model inside it
  DEPLOYED <model> <source id>                    or DEPLOY_FAILED <model> "<reason>", which stops the run, also
                                                  when the home's reviewer agent cannot be passed with --agents, or
                                                  the home's path holds a *, which a grant would read as any text,
                                                  or makes a reviewer's grant run into the grants beside it once
                                                  they are joined into its one --allowedTools value
  RUNTIME claude <version>
  TRANSCRIPT <scenario> <model> "<path>"          a run finished; its stream-json output, in the order runs end, one
                                                  line for each session of a trigger scenario's run
  REVIEWER <model> <model ID>[,<model ID>]        the models the reviewers ran on, and a trigger scenario's sessions,
                                                  or `none`
  GUARDED <scenario> <model> <role> files_read=<n> diff_read=<n>/<lines>
                                                  a reviewer of a run that counts, which the guard held, the
                                                  snapshot files the guard counted it reading, and the lines of its
                                                  diff it counted read of the diff's lines
  REFUSED <scenario> <model> <role> source-file|source-search "<path or pattern>"
                                                  a source command of a reviewer's that Claude Code itself refused,
                                                  whether or not the run counts, and the words that name its path or
                                                  pattern, which the cited block's line leaves out, as it could
                                                  name a path of the machine; a command the reviewer guard denied is
                                                  not named
  NOT_COUNTED <scenario> <model> <kind> "<reason>"
                                                  a record that counts for nothing, so each expectation of its
                                                  scenario and model fails with this kind and reason, but a by-name
                                                  run's `resolved`, judged on the session's calls as its kind says
                                                  when the run recorded no review: `run` when the
                                                  run recorded no review, or synthesis, of its own, because the
                                                  session ended before finalize or the synthesis, timed out, could
                                                  not start, did not list the skill, had a command denied, or its
                                                  fixture or document could not be staged, a trigger scenario's
                                                  session as above or with a stream line that is JSON but no event
                                                  object, or, with --records, no record file can be read; `record`
                                                  when a record does not show the model judged: no reviewer subagent
                                                  ran, reviewers or the session ran on another model, the session's
                                                  stream holds a line that is JSON but no event object, or for a
                                                  by-name scenario a message or tool call of the session's in a shape
                                                  it does not read, a reviewer no
                                                  guard held, a synthesis recorded inline, for another host, or by no
                                                  command the session's stream shows, a record the record contract or
                                                  the scenario's review version refuses, or a trigger record of
                                                  another model's
  PASS <skill> <scenario> <model> <expectation>
  FAIL <skill> <scenario> <model> <expectation> <kind> "<reason>"
                                                  <kind> is `judgment` for what the record shows, or the `run` or
                                                  `record` of its NOT_COUNTED line
  RUNS <scenario> <model> <passed>/<runs> all|some|none
                                                  with --runs above 1, or for a scenario marked varies, after the
                                                  outcomes, one per such scenario and model:
                                                  the runs that passed every expectation of theirs, of the runs, and
                                                  whether that is every run (all, the pass^k of k runs), some, which
                                                  is an inconsistent result, or none
  FAILED "<reason>"                               nothing was run or judged: the scenarios could not be loaded,
                                                  Claude Code is missing, the checkout follows another
                                                  repository's pull request or its branch cannot be read, or
                                                  --write's existing results file cannot be read or one of its
                                                  tables cannot be read, or the home cannot be made, as in a
                                                  temporary directory another account could rename; or, last, in
                                                  place of WROTE, after the run was judged and its home kept, the
                                                  results file, read again then, cannot be read or
                                                  written, or changed after that read
A run then prints, between a `CITATION BEGIN` and a `CITATION END` line, the Markdown a pull request's Validation
section cites it with: the command, a table with one row per scenario and one column per model, each cell the
expectations passed of those checked over every run, followed over several runs by `(<passed>/<runs> runs)`, the
RUNS line's count, or `(<passed>/<runs> runs; varies)` for a scenario marked varies, and ending with the expectations
whose finding was caught below its severity, when there are any, as in `4/5 (1 below severity)`, and in a text fence
the RUNTIME, REVIEWER, and GUARDED lines, each NOT_COUNTED line with its reason as the results file records it, and each
judgment's FAIL line, so the block names no path of the machine. With --records, the table alone follows the
outcomes. Then `WROTE <file>` when --write replaced the skill's
rows in docs/skill-evaluations.md, and `REMOVED "<dir>"` when nothing failed and the home is gone; otherwise the home
stays for its transcripts. Before `SAMPLE`, --write prints `KEPT <model>` for each model, in run order, no record of
which counted, every expectation on it failing with the `run` or `record` kind, and of which the skill has a row: such a
run measured nothing of the model, so its committed row stays as it was written rather than being replaced by `not run`
or a pass count of 0. A `resolved` judged on the session's calls alone is the session's, on SESSION_MODEL, so it
measures nothing of the model either. A model the skill has no row of loses nothing, and its row is written. When no
record of any model counted, every committed row stays and the skill's rows change only where a model had none.
Before `WROTE`, --write prints `SAMPLE <scenario> <model>`, with ` run=<run>` as above, with --runs above 1 or for a
scenario marked varies, the
run whose transcript the reader checks against its verdicts: of the runs that passed every expectation, the first after
the scenario and model the skill's row of the samples table names, in scenario order and then model order, wrapping
round, so successive recorded runs read each scenario on each model in turn. It replaces the skill's samples row with
that run, the run's date, and `unread`, or prints `SAMPLE none` and keeps the row when no run passed. A script grader
that passes a wrong run fails nothing, so only a reading of a passing transcript shows it. Since a passing run's home
is removed, the run keeps the home while it samples one: `REMOVED` then never follows `SAMPLE <scenario>`.
`--sample-read agrees` or `--sample-read disagrees`, given with the skill alone, runs nothing: it marks the skill's
unread samples row with the reading, `agrees` when the transcript shows what each verdict of that run says, and prints
`WROTE <file>`, or `FAILED "<reason>"` when the results file cannot be read, has no row of the skill, the row was
already read, or the file changed after this read it or cannot be written. A model none of whose reviewers ran, and of
which the skill has no row, is written in the results file as not run with a fixed
phrase for its first reason, such as `timed out after 1800 seconds` or `denied 2 commands`, which names no path of the
machine; the FAIL lines and the transcript keep the whole reason. --write reads the results table strictly before any
run: the header, its separator, then rows of the header's columns, each naming a skill, and nothing else between the
markers. Every other skill's row is written back as it was. Each cell is written through ejryan89-skill-core's
markdown_line, so no text a run recorded adds a cell or renders as markup, and evaluation_results reads it back as the
text it encodes, as it reads a row written before cells were encoded. A row's Runs cell is the runs of each scenario not
marked as varying, or of every scenario when each is, and with more than one, each scenario's counts in By scenario end
with the runs that passed every expectation, of the runs judged, as the citation's cells do; a marked scenario's always
do, ending `; varies` inside the parentheses, as `2/3 (2/3 runs; varies)`, in the citation's cells too, a separator no
cell splits on. The expectations whose finding was caught below its severity, which count as failed, come last inside
the parentheses, when there are any, as `2/3 (2/3 runs; varies; 1 below severity)`. A run none of whose judged part
ran, reviewers or a trigger scenario's sessions, is left out of both counts, as a scenario none of whose runs held a
judgment is `not run`, except a by-name run's `resolved` judged on the session's calls alone, which counts as that
run's one expectation, and makes a model none of whose reviewers ran a row whose Model ID is `none`. Such a run counts
among the scenario's runs only when that `resolved` failed, as a run that failed, so a run that measured nothing of
the reviewers never counts as one that passed. Several runs none of which counts read `(0/0 runs)`, so the cell still
says the scenario ran several times.

Exit status:
  0  no FAIL, FAILED, or DEPLOY_FAILED line
  1  a FAIL, FAILED, or DEPLOY_FAILED line
  2  a usage error

The result table's fields are described in docs/skill-evaluations.md. The tool calls models, so it is never part of
validation. See .claude/skills/evaluate-skill/SKILL.md for the workflow.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ejryan89-skill-core" / "scripts"))
from console import run_main

import argparse
import datetime
import os
import re
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import atomic_file
import json_writer
import private_folder
import whole_number
from agent_skills import NAME_PATTERN
from bounded_process import without_repository_variables
from evaluation_results import TableError, results_table, samples_table
from git_client import GitClient
from path_containment import resolved_path
from seconds_option import positive_seconds

from deployer import fsops, platform_support
from tools import checkout_trust, runtime_canary
from tools.runtime_canary import Runner
from tools.skill_evals_judging import Outcome, judge, not_counted_line, outcome_line, records_in, report, table
from tools.skill_evals_records import JUDGMENT, MODELS, RUN, Index
from tools.skill_evals_results import (
    kept_models,
    pick_sample,
    read_sample,
    replace_results,
    replace_sample,
    result_rows,
)
from tools.skill_evals_runs import (
    NO_REVIEW,
    Run,
    RunKey,
    Session,
    claude_version,
    prepare_home,
    run_all,
    run_keys,
    run_lines,
    run_token,
    runs_source,
)
from tools.skill_evals_scenarios import (
    REPOSITORY_ROOT,
    SCENARIO_ROOT,
    TRIGGER,
    VARYING_RUNS,
    Scenario,
    ScenarioError,
    load_scenarios,
    quote,
)

# Each write the tracked-write policy of tests/validation/fsops_platform.py finds here that is no write of a tracked
# file, with why.
TRACKED_WRITES_ALLOWED = {
    "tempfile.mkdtemp": "makes the throwaway homes the scenarios run in, under the temporary directory",
}
RESULTS_PATH = Path("docs/skill-evaluations.md")
RESULTS = REPOSITORY_ROOT / RESULTS_PATH
DEFAULT_TIMEOUT = 1800
DEFAULT_JOBS = 3


@dataclass(frozen=True, kw_only=True)
class Options:
    """The command line, read once from the parsed arguments."""

    skill: str
    records: Path | None
    # The --scenario and --model names in the order given, repeats included; no --model is every model.
    scenarios: tuple[str, ...]
    models: tuple[str, ...]
    write: bool
    timeout: float
    jobs: int
    runs: int

    @classmethod
    def parsed(cls, namespace: argparse.Namespace) -> Options:
        return cls(
            skill=namespace.skill,
            records=namespace.records,
            scenarios=tuple(namespace.scenario),
            models=tuple(namespace.model or ()),
            write=namespace.write,
            timeout=namespace.timeout,
            jobs=namespace.jobs,
            runs=namespace.runs,
        )

    def judged_models(self) -> list[str]:
        """The models a run judges: each given once, in the order given, or every model."""
        return list(dict.fromkeys(self.models or MODELS))


def command_line(options: Options) -> str:
    """The command that made the run, without --jobs, which changes no result."""
    words = ["python", "-B", "tools/skill_evals.py", options.skill]
    words += [word for name in dict.fromkeys(options.scenarios) for word in ("--scenario", name)]
    words += [word for name in dict.fromkeys(options.models) for word in ("--model", name)]
    if options.runs != 1:
        words += ["--runs", str(options.runs)]
    if options.timeout != DEFAULT_TIMEOUT:
        words += ["--timeout", f"{options.timeout:g}"]
    return " ".join([*words, *(["--write"] if options.write else [])])


def citation(
    skill: str,
    options: Options,
    version: str,
    scenarios: Sequence[Scenario],
    models: Sequence[str],
    runs: Mapping[RunKey, Run],
    outcomes: Sequence[Outcome],
) -> list[str]:
    """The Markdown a pull request's Validation section cites the run with: the command, the table, and in a text
    fence the runtime, the models the judged part ran on, each guarded reviewer, each refused source command, each run
    that counts for nothing with its reason as the results file records it, and each judgment that failed, none of which
    names a path of the machine."""
    facts = [f"RUNTIME claude {version}", *run_lines(scenarios, models, runs, cited=True)]
    facts += [
        not_counted_line(key[0], key[1], run.kind or RUN, run.recorded or NO_REVIEW, key[2])
        for key in run_keys(scenarios, models, runs)
        if (run := runs[key]).record is None
    ]
    facts += [outcome_line(skill, outcome) for outcome in outcomes if outcome.kind == JUDGMENT]
    fence = "`" * max([3, *(len(run) + 1 for fact in facts for run in re.findall("`+", fact))])
    return [
        f"`{command_line(options)}`",
        "",
        *table(scenarios, models, outcomes),
        "",
        f"{fence}text",
        *facts,
        fence,
    ]


def new_home() -> Path:
    return resolved_path(tempfile.mkdtemp(prefix="skill-evals-", dir=private_folder.temporary_directory()))


def this_checkout() -> str | None:
    """Why this checkout follows another repository's pull request, or None."""
    return checkout_trust.foreign_checkout(GitClient(), REPOSITORY_ROOT)


@dataclass(frozen=True)
class Seams:
    """What a run reaches outside this module, so tests can stand in for each."""

    runner: Runner = runtime_canary.run_process
    which: Callable[[str], str | None] = platform_support.find_executable
    deploy: Callable[[Path, Path], tuple[int, str]] = runtime_canary.deploy
    environment: Mapping[str, str] | None = None
    make_home: Callable[[], Path] = new_home
    today: Callable[[], datetime.date] = datetime.date.today
    results_root: Path = REPOSITORY_ROOT
    results_path: Path = RESULTS_PATH
    git: GitClient = field(default_factory=GitClient)
    checkout: Callable[[], str | None] = this_checkout

    @property
    def results(self) -> Path:
        """The results file, from the checkout's root."""
        return self.results_root / self.results_path


class ResultsChangedError(Exception):
    """Something else saved or removed the results file after it was read for the change this makes to it."""


def results_text(seams: Seams) -> str:
    """The results file's text as it is now; raise ScenarioError when it cannot be read, and TableError when its tables
    are not as written."""
    try:
        text = seams.results.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:  # missing, unreadable, or not UTF-8
        raise ScenarioError(f"cannot read {seams.results}: {exc}") from exc
    results_table(text)
    samples_table(text)
    return text


def preflight(write: bool, seams: Seams) -> str:
    """Claude Code's path; raise ScenarioError before any run when something a run needs is missing or the checkout
    follows another repository's pull request, and, with --write, what results_text raises."""
    executable = seams.which("claude")
    if executable is None:
        raise ScenarioError("Claude Code (claude) is not installed")
    refused = checkout_trust.refusal(seams.checkout)
    if refused is not None:
        raise ScenarioError(refused)
    if write:
        results_text(seams)
    return executable


def reviewed_skills(scenarios: Sequence[Scenario]) -> list[str]:
    """The skills the scenarios start a reviewer session on, each once: every scenario's but a trigger scenario's."""
    return list(dict.fromkeys(scenario.skill for scenario in scenarios if scenario.mode != TRIGGER))


def evaluate(skill: str, scenarios: Sequence[Scenario], options: Options, seams: Seams) -> int:
    """Run every scenario on every model from throwaway homes, judge the records, and print the result."""
    models = options.judged_models()
    # Without git's repository-selecting variables, so neither the version probe nor a session, nor anything the
    # session starts, reads the repository a shell's `GIT_DIR` names rather than the throwaway home.
    base = without_repository_variables(os.environ if seams.environment is None else seams.environment)
    try:
        executable = preflight(options.write, seams)
    except (ScenarioError, TableError) as exc:
        print(f"FAILED {quote(str(exc))}")
        return 1
    try:
        root = seams.make_home()
    except OSError as exc:
        print(f"FAILED {quote(f'cannot make the evaluation home: {exc}')}")
        return 1
    print(f"HOME {quote(runtime_canary.forward(root))}", flush=True)
    homes = {model: root / model for model in models}
    for model, home in homes.items():
        reason = prepare_home(home, model, seams.deploy, reviewed_skills(scenarios))
        if reason:
            print(f"DEPLOY_FAILED {model} {quote(reason)}")
            return 1
        print(f"DEPLOYED {model} {runtime_canary.source_id(REPOSITORY_ROOT)}", flush=True)
    version = claude_version(executable, seams.runner, base, root)
    print(f"RUNTIME claude {version}", flush=True)
    session = Session(executable, base, seams.runner, options.timeout, seams.git)
    runs = run_all(scenarios, homes, session, options.jobs, options.runs)
    for line in run_lines(scenarios, models, runs):
        print(line)
    outcomes = judge(scenarios, models, runs_source(runs), options.runs)
    failed = report(skill, outcomes)
    print("CITATION BEGIN")
    for line in citation(skill, options, version, scenarios, models, runs, outcomes):
        print(line)
    print("CITATION END")
    sample: tuple[str, str, Index] | None = None
    if options.write:
        # Read again, since the sessions ran for as long as anyone may have saved a change to the file.
        try:
            text = results_text(seams)
        except (ScenarioError, TableError) as exc:
            print(f"FAILED {quote(str(exc))}")
            return 1
        rows = result_rows(skill, scenarios, models, outcomes, runs, version, seams.today())
        kept = kept_models(text, skill, models, outcomes)
        for model in kept:
            print(f"KEPT {model}")
        written = replace_results(text, skill, rows, kept)
        sample = pick_sample(skill, scenarios, models, outcomes, written)
        if sample is None:
            print("SAMPLE none")
        else:
            written = replace_sample(written, skill, sample, seams.today())
            print(f"SAMPLE {sample[0]} {sample[1]}{run_token(sample[2])}")
        if not write_results(seams, text, written):
            return 1
        print(f"WROTE {runtime_canary.forward(seams.results)}")
    if not failed and sample is None:
        fsops.remove(root)
        print(f"REMOVED {quote(runtime_canary.forward(root))}")
    return 1 if failed else 0


def skill_name(value: str) -> str:
    if not NAME_PATTERN.fullmatch(value):
        raise argparse.ArgumentTypeError(f"must be a skill's name, a folder under {SCENARIO_ROOT}, not {value}")
    return value


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Run a skill's scenarios on each model and judge their records.")
    result.add_argument(
        "skill", type=skill_name, help="the skill whose scenarios to judge, a folder under tests/fixtures/skill-evals"
    )
    result.add_argument(
        "--records",
        type=Path,
        help="judge a folder of <scenario>/<model>.json records, or <scenario>/<model>-<run>.json for each run of a "
        "scenario run more than once; run nothing",
    )
    result.add_argument("--scenario", action="append", default=[], help="judge only this scenario (repeatable)")
    result.add_argument("--model", action="append", choices=list(MODELS), help="judge only this model (repeatable)")
    result.add_argument("--write", action="store_true", help="replace the skill's rows in docs/skill-evaluations.md")
    result.add_argument(
        "--timeout",
        type=positive_seconds,
        default=DEFAULT_TIMEOUT,
        help=f"seconds for each run (default {DEFAULT_TIMEOUT})",
    )
    result.add_argument(
        "--jobs", type=whole_number.argument(1), default=DEFAULT_JOBS, help=f"runs at once (default {DEFAULT_JOBS})"
    )
    result.add_argument(
        "--runs",
        type=whole_number.argument(1),
        default=1,
        help="runs of each scenario on each model, each judged (default 1); a scenario marked varies runs at least "
        f"{VARYING_RUNS} times",
    )
    result.add_argument(
        "--sample-read",
        choices=["agrees", "disagrees"],
        help="record what the transcript the last --write run sampled shows, and run nothing",
    )
    return result


def gives_another_option(argv: Sequence[str]) -> bool:
    """Whether `argv` gives an option besides the skill and `--sample-read`, whatever its value: parsed with each
    such option's default replaced by None, so one given at its default value is given as surely as one given at
    another."""
    probe = parser()
    probe.set_defaults(records=None, scenario=None, model=None, write=None, timeout=None, jobs=None, runs=None)
    given = probe.parse_args(argv)
    others = (given.records, given.scenario, given.model, given.write, given.timeout, given.jobs, given.runs)
    return any(value is not None for value in others)


def record_reading(skill: str, reading: str, seams: Seams) -> int:
    """Mark the skill's sampled transcript in the results file with the reader's reading."""
    results = seams.results
    try:
        read = results.read_text(encoding="utf-8")
        text = read_sample(read, skill, reading)
    except (
        OSError,
        UnicodeDecodeError,
        json_writer.JsonWriteRefused,
        ScenarioError,
        TableError,
    ) as exc:  # a results file missing, not UTF-8, or not as read
        print(f"FAILED {quote(str(exc))}")
        return 1
    if not write_results(seams, read, text):
        return 1
    print(f"WROTE {runtime_canary.forward(results)}")
    return 0


def write_results(seams: Seams, read: str, text: str) -> bool:
    """Replace the results file, which held `read` when `text` was made from it, or print FAILED naming why it is not
    written and return False: it cannot be, or it no longer holds `read`, as just before each try of the replace. It is
    written in the place of a link at its path, never through it, and a link at a folder on the way refuses the write.
    """

    def unchanged() -> None:
        try:
            held = seams.results.read_text(encoding="utf-8")
        except (FileNotFoundError, UnicodeDecodeError):
            held = None
        if held != read:
            raise ResultsChangedError(
                f"{seams.results} changed after this read it, so it is left as it is; run this again to write to it"
            )

    try:
        atomic_file.replace_tracked(seams.results_root, seams.results_path, text, check=unchanged)
    except ResultsChangedError as exc:
        print(f"FAILED {quote(str(exc))}")
        return False
    except OSError as exc:
        print(f"FAILED {quote(f'the results file cannot be written: {exc}')}")
        return False
    return True


def main(argv: Sequence[str], root: Path = SCENARIO_ROOT, seams: Seams | None = None) -> int:
    command = parser()
    namespace = command.parse_args(argv)
    options = Options.parsed(namespace)
    if namespace.sample_read is not None:
        if gives_another_option(argv):
            command.error("--sample-read takes the skill alone and runs nothing")
        return record_reading(options.skill, namespace.sample_read, seams or Seams())
    if options.write and (options.records or options.scenarios or options.models):
        command.error("--write records a full run: every scenario on every model, with no --records")
    try:
        scenarios = load_scenarios(options.skill, list(options.scenarios), root)
    except ScenarioError as exc:
        print(f"FAILED {quote(str(exc))}")
        return 1
    if options.records is None:
        return evaluate(options.skill, scenarios, options, seams or Seams())
    models = options.judged_models()
    outcomes = judge(scenarios, models, records_in(options.records), options.runs)
    failed = report(options.skill, outcomes)
    for line in table(scenarios, models, outcomes):
        print(line)
    return 1 if failed else 0


if __name__ == "__main__":
    run_main(lambda: main(sys.argv[1:]), errors="backslashreplace")
