# Implementing changes

This is the implementation profile for this repository. The `implement-change` repository skill
(`.claude/skills/implement-change/`) carries the generic procedure and reads every repository-specific fact from the
sections below. `tests/tools/test_implementing_changes_profile.py` fails when a section goes missing or one it does
not name appears. The skill that adds or changes a skill, shipped under `skills/` or repository-only under `.claude/skills/`, `change-skill`, builds on `implement-change`.

## Size gate

A change skips the plan and is implemented directly only when all of these hold:

- one component changes (one skill, one deployer module, one tool, or one document);
- the fix is known before exploring;
- no design choice remains;
- no contract file is touched.

Anything else is planned first.

**Design first for a new mechanism.** A change adds a mechanism when it adds any of these: a refusal, a `FAILED`
line, an argument, a status line, or an exit code, each a contract change an upgrade note states; a reader of outside
input, such as an issue, a pull request, a runtime's output, or a file the user writes; a validation policy; or a
field a run persists in its state or record. Such a change starts with a short design, written before any code: the
cases it must handle, what it refuses, what it leaves alone, and the existing callers it changes. One review, which
the maintainer or the session governing the work chooses, reads the design, and code is written only after its
findings are settled, so a case the design leaves out is found before the next issue finds it. The pull request records
the design in a short `Design` paragraph of its body or a link to the reviewed design, or the issue records it. The
design is owed even by a change that meets every condition above, so this is the gate's one exception: a change that
adds a mechanism is designed before it is implemented, plan or no plan. A plain fix that adds none of them skips it. A
fix still adds a reader, a policy, or another mechanism only where [Validation](#validation) allows one, for a defect
class that has escaped at least twice or reaches a user, with the maintainer's approval; the design is how that
proposal is written.

## Worktree

A session starts in one of two places.

- **In the hub.** Pull `main` there first (`git pull --ff-only origin main`), since a new worktree branches from the
  hub's local `main`. Then run `python tools/worktrees.py new <kind> <name>` with the change's title type as the kind, such as
  `feat` or `fix` (see [Pull requests](#pull-requests)), and enter the printed path (in Claude Code, `EnterWorktree`
  with `path:`).
- **In a worktree a runtime already made**, such as the `.claude/worktrees/<name>` on a `claude/<name>` branch that
  the Claude desktop app creates before the session starts. Stay in it and create no second tree: the unused one and
  its branch would have no pull request, so `repo-cleanup` keeps them and reports them. Before reading or editing,
  run `git fetch origin main` and `git merge --ff-only origin/main`, which moves a branch with no commits of its own
  to the current base.

If intake or the bug class changes the type after `new` named the branch, rename it with
`git branch -m '<type>/<name>'` before its first push. [Parallel sessions](parallel-sessions.md) explains why and how
a worktree is retired.

## Validation

Validation is continuous integration's job: the `Validation` check runs `python -B tests/run_validation.py`, split
across its Windows legs and its Linux legs, and on a merge train, a push to `main`, the weekly schedule, and a dispatch
its macOS legs too, in full on every push and on every pull request that is not documentation-only. A
documentation-only pull request runs the subset the runner selects (the policy checks, the suites that name or read a
changed file, and, when a changed file is Markdown, the Markdown fence checks), and a pull request merges only when the
check passes on each platform its run covers. A pull request's own run skips the macOS legs, so its macOS coverage comes from
its merge train's run: a break on macOS alone fails the train, and is found by bisecting the train's members, never on
`main`. The `Pull request title and body` check, which
`.github/workflows/pull-request-text.yml` runs on each event that changes the title or the body and on each push, is
required beside it: it runs the checks step 4 below names, on the text its own event carries, and the legs leave
those checks out with `--no-pr-checks`, so an edit of the text never reruns them. A change of the pull request's base
fails it, on that edit and on every later run, until a push, or closing and reopening the pull request, runs
Validation against the new base.

Locally, while the change takes shape, run what it directly touches:

1. Each suite the change adds or changes, and each suite of a module or script it changes, one at a time, as the
   runner starts it: a Python suite with `python -B -m pytest <suite> --basetemp <folder>`, with a base folder of its
   own for its temporary folders, under the pytest variables "Validation" in `.github/CONTRIBUTING.md` names, a Bash or
   PowerShell suite as a program, or any of them through the runner with `-k <suite path>`.
2. Each new regression test before the fix it covers. Every fix is test-driven: write its regression test first, run
   it on the unfixed code and see it fail, then write the fix and see the test pass. A documentation-only change, which
   no unit test correlates with, is exempt. A fix may depart from that order, and its pull request body then says why
   under `## Validation`.
3. For a changed Python file, ruff and mypy through the runner's jobs: `-k ruff`, the format and lint checks, which
   take seconds over the whole tree, and the type checks the `implement-change` repository skill's
   `pull_request.py type-checks --base origin/main` names, by running its `RUN` line as printed. For a file whose own
   root nothing else imports, such as a skill's `scripts/` outside `mypy_path`, or a suite directly under `tests/` or in
   a `tests/` folder `mypy_path` does not list, that line runs exactly the jobs that read it: the run of the roots
   checked together and, for each root `mypy-strict` lists under `[tool.validation]` in `pyproject.toml`, its own strict
   run, `static type check (mypy --strict <root>)`, or a skill's own run. A suite is checked by the strict run of its own root, `tests`, whatever root the module it tests
   sits in. A change that can break another root's run selects every type check, `-k 'static type check'`, and says
   why on a `TYPE_CHECK_ALL` line: a change to `pyproject.toml` or the development dependencies, which configure and
   pin every check, or a Python file in a folder other roots import, `deployer/`, `tools/`, or a folder `mypy_path`
   lists. That covers ejryan89-skill-core's `scripts/` and a `tools/` module whose suite reaches a name the module
   stops exporting. The strict runs are the ones continuous integration fails, so run that line rather than `mypy` on
   a file or the roots together.
4. Once the title and the body are written, the checks that read them, and only those. Given with none of the options
   that select jobs or a leg, which `pull_request_only` in `tests/run_validation.py` names, `--pr-title` and `--pr-body`
   limit the run to the pull-request checks, the policy classes `PULL_REQUEST_POLICIES` in `tests/run_validation.py`
   collects, start no suite, and say so:

```powershell
python -B tests/run_validation.py --pr-title '<title file>' --pr-body '<body file>'
```

Before every push, the first included, run the checks continuous integration most often fails a change for, with the
`implement-change` repository skill's `local_checks.py --base origin/main`, adding `--title-file` and `--body-file` once
they exist. It runs the runner's `--pre-push` selection, then the type checks item 3 names with
`VALIDATION_MYPY_PLATFORM=win32`, which has mypy read the code as Windows' legs do, so a Windows-only type error, such as
a call of `os.mkfifo`, fails on macOS and Linux too, and prints `READY` only when both runs pass. `--pre-push` runs the
`--changed` selection below, whole suites and no `-k`, for a narrow change. A change is wide when a changed file is in
`deployer/`, `deploy.py`, or ejryan89-skill-core, which most suites import, or when its `--changed` selection holds more
than `PRE_PUSH_WIDE_SHARE` in `tests/validation/job_selection.py` of the recorded seconds of every job; such a selection
comes close to a full run, which no session runs locally. For a wide change it runs the policy checks, the static checks
of each kind of file changed, and the suites that read or run a changed file (a changed suite, one that imports a
changed module itself or names a changed file, one in the changed module's own skill `scripts/` that imports it through
other modules of that folder, and the suites `CHANGE_REACHES` adds for it, such as the fault corpus for a Python file,
but for the near-full runs `PRE_PUSH_LEFT_OUT` names, the deployer's suites and every Python suite; a suite that reaches
a changed module only through another skill's modules is left to continuous integration),
on at most `PRE_PUSH_WORKERS` workers, names each, and leaves the rest to continuous integration. When it cannot tell
the files changed since the base, it refuses with exit 2 and names the base to fetch, rather than run every suite. The
mutation gate's reach leaves out the whole-tree suites (`WHOLE_TREE_SUITES` in `tests/validation/job_selection.py`)
for the files they read as text or a syntax tree, which no mutant changes, so a later change only they read keeps its
verdict; a whole-tree suite that imports or names a mutated module stays in its reach. Some of them run a module on the
files they read: the captured-sample, corpus, runtime-canary, skill-evaluation, trigger, and runtime-prompt suites on
their fixtures, and the runtime-needs and source-tree audit suites, which import audit-skill's modules, the plugin
suites, and the runtime-prompt suite on the files of the skills they read. The gate keeps
the verdict when such a file changes and does not run again for it, so a change to one can leave a verdict standing that
the module's mutants would no longer earn.

Before those runs, `local_checks.py` sweeps the repository's text for each statement the change renames or removes,
since a document left stating the old one is the drift audits most often find after a merge. It takes the statements
from the change since the merge base, as ejryan89-skill-core's `removed_statements.py` lists them: a deleted or renamed
file's old path, a removed public identifier in more than one part, a long option a script declares, a printed
upper-case word, and an `Exit status:` code. It searches `docs/`, `agents/`, `.github/`, the top-level Markdown, every
`SKILL.md` and `references/` file, and the docstrings of every Python file but a suite. It leaves out the fixtures, the
runtime-prompt samples, the upgrade notes, the evaluation results, and every line the change adds. Each line that still
states one prints as `STATEMENT <file>:<line> <kind> <text> <changed file>`, and nothing prints when none does; an
`UNSWEPT <path> <why>` line names a changed path the diff reader refuses, or a file holding such a line whose path a
line cannot print as it is, so no `STATEMENT` names it, whose statements are then searched for by hand. A hit is the
author's to judge and never changes the result: update the line, or leave history and another thing of the same name as
they are. The `documentation-drift` reviewer is given the hits in the documents it searches, up to a
bound, but no option or word of a changed script the snapshot leaves out, such as one past its size limit, so a hit left
unjudged there is judged again in review, and one of those it is not given is the author's alone.

`--changed`, from the files changed since `origin/main`, committed, uncommitted, or untracked, selects the policy checks, the static checks that read the kinds of file changed (for Python, the format,
lint, and type checks), and the suites the change reaches: a changed suite, a suite that imports a changed module
directly or through others, one that names a changed file or such an importer, by a path it writes whole or joins from
string literals with `/`, one in the `scripts/` of the skill a
changed file sits in, and the suites `CHANGE_REACHES` in `tests/validation/job_selection.py` adds, such as the
deployer's rendering suite for a change under `skills/` and the suites that read the floors for a change to a tool
floor, and the suites that read the whole tree by a walk or a glob, such as the review routing suite for any change,
the cross-skill suite for a repository skill's `SKILL.md`, a Markdown file under `docs/` or `skills/`, an agent, a
skill's metadata, or a validation policy or program under `tests/`, the outside-review suite for a deployer module or
a shipped skill's script, audit-skill's
source-tree suite for any file of a shipped or repository skill, a skill's metadata, an agent, or a runtime prompt
sample under `docs/runtime-prompts/`, the plugin suites for any file of a shipped skill, its metadata, or an agent,
the trigger suite for a shipped skill's `SKILL.md`, and the
malformed-input reader and refusal scans for a Python module in a folder they scan, and its change-places scan
for a shipped skill's script module, a new one included. A reach no
file name or import shows goes in that table, never in a list a contributor keeps. `-k <pattern>` instead runs only the policies and suites whose name or path matches, as when
rerunning one suite, and a pattern that matches nothing, even beside one that matches, is refused.

The runner decides what a documentation-only change needs. When every file changed since `origin/main` (the pull
request's base in continuous integration), uncommitted or untracked, is under `docs/` or `.github/ISSUE_TEMPLATE/`, or
is the top-level `README.md`, `CLAUDE.md`, or `AGENTS.md`, or `.github/CONTRIBUTING.md`, `.github/SECURITY.md`, or
`.github/pull_request_template.md`, it runs the policy checks and only the suites that name a changed file or that
`CHANGE_REACHES` adds for one, such as the cross-skill suite, which reads every document under `docs/`, and, when
any changed file is Markdown, the PowerShell analyzer and the ShellCheck check of Markdown Bash fences, since those read
the fences a documentation change can break. The Python format, lint, and type checks and the shell checks of skill
scripts do not run, since no documentation file reaches them. Any other change, or one it cannot determine, runs every
suite, and so does `--full`, which the workflow passes on a push. Markdown under `skills/`, `agents/`, and `.claude/` is
skill and agent behavior, not documentation. `DOCUMENTATION_FILES` and `DOCUMENTATION_DIRECTORIES` in
`tests/run_validation.py` name only files no suite executes.

A guard, gate, verdict, count, or measurement has a test in which its evidence never existed, as item 5 of
[Validation](adding-a-skill.md#validation) in the skill contract states, and a validation policy refuses an empty listing
of files, or an empty repository it walks itself, which `empty_listing_problems` holds.

A defect or drift found after its change merged is an instance of a pattern in the [lessons catalogue](lessons.md).
The pull request that fixes it cites the pattern it violated and runs that pattern's **Search for** forms across the
repository, which is the sibling search the fix names, deciding each hit as [Pull requests](#pull-requests) says; when
no pattern covers the defect, the pull request adds one, with its rule, any mechanism that applies it, the guard that
refuses it or the reason it has none, and the forms to search for. The fix always leaves a regression test that fails
with it reverted. It leaves a new guard, a validation policy, a reader, or another mechanism, only for a defect class
that has escaped at least twice or one that reaches a user, and the pull request that proposes one states what it
stops and what it costs to keep, its parser, its fixtures, and its false positives, for the maintainer to approve as a
standing rule ([Decisions](design.md#decisions)); a pattern with no guard names its reason under **No guard**. A fix
that adds a mechanism or a guard adds it to its pattern.
Validation fails a pattern with no search, one with neither a guard nor the reason no guard can yet, whatever
mechanism it names, a prompt pattern that names no prompt, and each prompt, mechanism, or guard that does not
resolve. A course-correction a prompt caused, such as a check named without its command or a rule the followed prompt
never reached, is an instance of a pattern under the catalogue's Prompt patterns, recorded the same way.

Before a change is planned, or implemented when the size gate skips the plan, the `implement-change` repository
skill's `lessons_patterns.py` lists the catalogue's patterns the files the change will touch meet: each pattern whose
**Use** names a module a file is or a mechanism it uses, each prompt pattern whose **Prompt** names a file, and each
whose **Search for** forms occur in a file. A use or
a form is left out as common when more than ten of the repository's other tracked files hold it and more than four in a
hundred of them do, among the files of its kind or, for a form only, among the files of every kind. A common form
still counts in a file inside a place its own `;`-separated clause of the **Search for** names, and a file that is the
module always counts. The author reads those patterns before writing code and names the ones that apply in the plan
or the pull request, so a known pattern is met while planning rather than in review. `change-skill` runs the same step
before it plans a skill. For a defect in platform-specific code or prose, the skill's `platform_siblings.py` lists the
branches and sentences that cover every platform but Windows and name Linux alone, for the author to judge.
For a change that resolves an issue, the skill's `fix_brief.py` writes the brief the plan
starts from: the files and symbols the issue names, each symbol's callers, each file's twins, those patterns, the
*Contract files* entries that name the files, and the rules every fix session meets, which
`.claude/skills/implement-change/references/brief.md` holds, so a brief written for parallel sessions points at it
rather than restating them.

A test that holds a document's promise, such as a status line, an error line, or a listed construct, takes its
expected wording from that document, or from the one constant the code and the document both use, never from a copy
restated in the test, so the test cannot pin a change the document does not make. A shared constant's text is pinned
once, in one test that compares the constant with an independent literal, so a change to the text fails until that
pin changes with it; every other test takes the text from the constant. A contract value a decision in
[Design](design.md) fixes, such as what a plugin answers for a template token, is pinned the same way, and the pin
says beside it that it is a pinned contract value and which decision fixes it. No validation check holds this
rule, since a literal a test restates from a document cannot be told from one the test needs for itself; review holds
it.

Run the suite in full locally only when the change's reach warrants it, such as a validation policy or the runner.
When a leg fails in continuous integration, reproduce that leg with
`python -B tests/run_validation.py --shard <index>/<count>`, adding `--full` for a push, schedule, or dispatch leg,
which the workflow runs with it: the runner deals the legs after it selects, so without `--full` a branch whose changes
are all documentation deals a different leg. A pull-request leg needs no `--full`. Bringing an open pull request current
with its base needs no local rerun, since continuous integration runs on the result.

The gates that call a model never run in continuous integration, so they stay with the author: a change to skill
paths, `allowed-tools`, runtime adapters, or agents runs the `runtime-canary` repository skill, a change to a skill's
prompt, description, model guidance, or reviewer instructions runs each `evaluate-skill` evaluation `change_skill.py gates` owes,
the review evaluation of each skill with a review scenario, any but a trigger one, whose `skill_deps` reach a changed skill, and the trigger evaluation of a shipped skill the model may start whose description is new or changed, and a change to a
skill under `skills/` or `.claude/skills/` runs `audit-skill` where "Audit the cost" in `.claude/skills/change-skill/SKILL.md`
owes it. A canary run that started the real profile's
installed copy of a skill, which no runtime keeps out of a model's reach, tested nothing: the canary prints it
`UNCOUNTED`, runs the skill again, and judges only the last run, so the record holds every `UNCOUNTED` line beside the
run that counted, and a rerun of the whole canary chosen because it passed is no result. `CLAUDE.md` ("Required
validation") holds
the rules validation enforces.

The `Mutation gate` job of the `Mutation` workflow is not a required check, and it runs once a pull request is ready,
never on a push to it: when the pull request opens or reopens other than as a draft, and when a draft is marked ready,
as [Pull requests](#pull-requests) says. A draft's opening starts none of its jobs. Closing or merging a pull request
cancels its run, which then leaves no verdict, and a merge train's run makes no mutants, since each of its members had
its own gate. To run it again on a later head, mark the pull request a draft and ready again; re-running a run's jobs
replays its event, and so tests the commit that run tested. Its summary ends by naming the pull request's head it tested, merged into the base
as the commit the run checked out, and GitHub shows the run's checks on that head alone, so after a later push the
summary is the record of the head it names, not of the new one. It mutates
the lines the pull request adds or changes in each Python module under `deployer/`, `tools/`, a skill's `scripts/`, or a
repository skill's `scripts/`, and in each validation policy directly under `tests/validation/`, whose fixture suite
`tests/validation/test_<module>.py` reaches it, and in each validation program directly under `tests/`, such as
`tests/run_validation.py`, beside its own suite, suites, `conftest.py`, and the suites' own fixtures left out, with mutmut's operators, and runs each mutant against
the suites that executed the statement holding its line unmutated, as coverage.py measured them, until one fails, so a
mutant on a continuation line of a multi-line statement is reached when that statement ran. Of each such suite it runs
only the tests that ran the statement, as coverage.py's test-function contexts recorded them, or that started, while
their test ran, the process that ran it, and the whole suite when anything else ran it too: a set-up, a fixture, an
import, or a process started outside a test's call. Before the reach pass it measures a canary suite, and a reach run
that no longer measures the suite's own process and the process its test starts, each line named with that test, fails
the job. A mutant of a module-level assignment, such as a table or a compiled pattern, runs at import, so it runs
instead the tests that ran a line reading a name it binds, when only the module's functions read those names and no
other file names one, and the whole of each reaching suite otherwise. A mutation anchored on an expression that starts
on an unchanged line, such as removing an argument from a call that opens above the change, is left out. A line of a
module-level sanction table, a name ending in `_ALLOWED` such as `FSOPS_ALLOWED`, makes no mutant: the module's suites
never read it, and the validation policy that does fails an entry that does not match what the module holds, so the
gate skips the table, names it and its policy in the step summary, and fails when a changed table is one no policy
under `tests/validation/` names under a constant ending in `ALLOWANCE`. Routing each table mutant to its policy instead
was declined: a policy run reads the whole repository's Python, its fixture suite reads synthetic inputs rather than
the table, and a policy that does not check an entry's reason would leave that mutant alive anyway. The body of a
policy's own check, a test method of a `unittest.TestCase` class under `tests/validation/`, makes no mutant either and
is named in the step summary, unless another file constructs the class: validation alone runs it, on a repository that
meets it, where a check a mutant weakened would still pass. Put what such a check decides in a function of the module
that the fixture suite calls, whose lines keep their mutants. Its step
summary gives each module's changed lines and kill ratio, names each changed module whose changed lines yield no mutant,
names each surviving mutant by its line, the mutation, and the suites it passed, with how many of a suite's tests
ran when not all did, and names each mutant not reached by its line and the mutation, as the run log does beside
each mutant killed and each that survived. A line that says no suite executed the mutant's statement asks for a test;
one that says no measured suite did counts the suites on each leg whose reach went unmeasured or that failed unmutated,
any of which may execute it; a pull request that changes no such module gets one line saying so. Each
leg's reach is measured once, before any mutant runs: the select job deals the suites that reach the leg's modules into
reach jobs by what each is expected to cost under coverage, from its recorded time, each job measuring its suites
unmutated for at most `REACH_MINUTES`. A suite expected to cost more than `REACH_PART_SECONDS` is dealt in the shards
Validation runs it in, and counts as measured only when each of them is; one with a shard expected past
`REACH_MINUTES` is never measured, which the select job's log names. The deal job then deals each leg's mutants into shards,
each a job of its own, by what each mutant costs when it survives every suite planned for it, as the reach shows, into
as many shards as the cap needs, at most `MAX_SHARDS`, so a small change runs in one job and a large one gets its
verdict in a shard's share of the time, and each shard gives its mutants its whole cap on the reach its leg measured.
A suite a reach job left unmeasured, as a job stopped before its end leaves the rest of its suites, or saw fail, is the
leg's as if the leg had measured it. The join reads each shard's outcomes as it would a whole leg's, and a shard whose
record names another leg or shard, or holds another share, or a shard's record with no deal stops it. A leg step rewrites its record after
each mutant, marked as not ended until its last write, and its upload runs whatever the step did, so a step that failed,
was cancelled, or ran past its own time limit keeps the outcomes it reached; a shard that left no record, as a
runner's shutdown or the job's own time limit leaves one, since neither runs a later step, is read as stopped before
its first mutant, its mutants not run, and the summary names each stopped step. Past the cap no suite starts, and
each suite's bound is clipped to what is left before the gate's stop, `STOP_GRACE_MINUTES` past the cap and inside
the leg step's own limit; a suite the stop cuts short judged nothing, so its mutant is not run. The stop holds a
local run too, a whole run and the `unrun` step alike: a local run that left mutants not run so has still ended,
and `unrun` refuses to resume a run that ended, so remove its local file to run them again. Within a shard the mutants
run from one queue that takes one from each module in turn, and each shard is capped by `DEFAULT_MINUTES` in the gate.
A run the cap cuts
short, leaving a mutant not run, or a suite's reach unmeasured on a leg where a mutant it ran survived or went
unreached, is unfinished: its summary's first line says so, naming each module's mutants not run and how many lie on
lines that run at import, and the job fails. So is a run with a suite that failed unmutated on such a leg, which ran
against no mutant there; fix what the log shows it failed on, then rerun the gate. A suite whose reach was not measured
asks for no smaller change: run the `unrun` step, which measures it on your machine, as below. Where a run on your
machine left it, run that step again, or the whole gate where that was the run, with a longer `--minutes`, first
removing the local file of an `unrun` step that ended. A suite named for coverage data
written after `coverage combine`, or a reach folder left behind, started a process that outlived it: end that process
within its test. A suite left unmeasured or failed
beside only mutants killed on either leg opens no
verdict, since nothing it could do changes a kill, so the run finishes and the summary says so beside the suite's name. An unfinished gate is not
a verdict, whatever its table shows. Once a leg's reach is measured, before its mutants run, the deal job estimates
what they need, each at its first suite's unmutated time, and when that is more than every shard's cap holds, its log
warns, naming the
modules to move into pull requests of their own and each whose change alone needs more; an unfinished run's summary
repeats the advice. A fix the gate cannot finish is split, as that advice names, or its module-level tables moved into
the functions that use them, until its gate finishes: it is not judged by hand. Where a split cannot help, as for a
change that must land in one piece, run the mutants left without a verdict on your machine with the gate's own step,
never by applying them by hand. Download the run's mutants and every shard's outcomes into one folder, with
`gh run download <run> --pattern 'mutation-*' --dir '<folder>'`, which puts each artifact in a folder of its own
there, where the step reads it. Check out the commit the run tested, which the selection records as its `head` (the merge commit
of a pull request's run, fetched with `git fetch origin '<head>'`), since its suites judged every other mutant, and run
`python -B tools/mutation_gate.py --minutes <cap> unrun '<folder>'` on the platform of each leg that left mutants
without a verdict, on a machine with nothing else heavy running, since a timeout it records is taken as confirmed. It
runs those mutants alone, keeps every outcome CI gave the others, refuses any other HEAD, a module whose text is not
the one the mutants were made from, and a run whose gate recorded each mutant as its module's whole text, as an earlier
release did, which only a new run of the gate replaces, writes its outcomes to `local-<leg>.json` beside the leg's as it goes, and prints
the join's summary, naming the
local run beside the leg, whose survivors are then ruled on as a CI run's are.
Stopped partway, by Ctrl-C or by the machine, it keeps the outcomes it reached: its suites start in process groups of
their own, so the interrupt reaches the gate alone and the mutants it was running end as they would have. Run it again
and it resumes, running only what the stopped run left without a verdict, not run or errored, and its survivors and
unreached mutants while it judged them without a suite, and keeping the rest; a run that ended stops it, a local file
from another commit stops it and the join, and removing the file runs the leg's mutants anew.
A CI leg's timeout judges nothing until such a run confirms it: a runner's load can stretch a suite past its limit as
surely as a mutant that makes a loop endless, so a run with one is unfinished, its summary counts confirmed and
unconfirmed timeouts apart, and `unrun` runs each again, counting it as timed out only when it times out there too.
A finished run that made mutants leaves its verdict in the workflow's cache, and the next run of the pull request
carries it instead of running any mutant when it makes the same mutants of the same module texts, reached by the same
suites, and no file that changed since the tree that verdict tested reaches one of those suites, the gate's own module
or one it imports, its lock, its workflow, or `pyproject.toml`; the summary's first line then names the run the
verdict came from, followed by that run's summary. So a run started again after a merge of the base, or a change to
documents or to suites that cannot reach the mutants, carries the verdict, while one after a kill commit, which changes
a suite that reaches them, runs the mutants again, as it must to show the kill. The summary of a finished run, or of
the run a carried verdict names, is the record for the head it names: read it, and for a
surviving mutant on a line the pull request changed that alters behavior a caller relies on, such as a refusal or a line
a document or test treats as a contract, add the test that kills it, or name it as equivalent, once the gate has run,
and copy no result into the pull request. The ruling may come after the merge, but the run cannot: the gate is not a
required check and runs while the last `Validation` run does, so a merge that comes first cancels it, and a cancelled
run leaves no mutant to rule on. A mutant that only changes text no reader depends on
needs neither, and no kill ratio is copied anywhere.
mutmut refuses Windows, so the mutants are made on Linux and run on a Linux leg for every module and on a Windows leg,
which never runs mutmut, for each module whose behavior differs on Windows: `deployer/platform_support.py` and
the ejryan89-skill-core seam modules `CLAUDE.md` names, each module that imports one, each that holds a
`PLATFORM_ALLOWED` table, and each whose own code reads the platform in any expression, through a token of any kind
the platform policy's `PLATFORM_TOKENS` catalogues, such as `sys.platform`, `msvcrt`, or `creationflags`, or a
separator or the null device, such as `os.altsep`. Each process of a suite's run may hold at most the gate's `MEMORY_BOUND` of data on Linux, and commit at most as much
on Windows, through its job object, so a mutant that allocates without end fails with a MemoryError, and a nonzero exit whose output shows one raised kills the mutant. A test
module pytest fails to collect kills the mutant too, as a mutant that breaks an import does, and so does pytest's
internal error when a `SystemExit` ended a test module's import, which pytest lets end its run rather than collect as
a failure, as ejryan89-skill-core's `MissingSibling` does when a mutant breaks a `sibling_scripts` call. Any other suite
run that ends with neither a pass, a test failure, nor such a failed collection judges
nothing, so its mutant is errored, which leaves the run unfinished like a mutant not run. A mutant either leg killed counts as killed, and the summary's table names the legs that ran each module and
lists each mutant one leg alone killed, so a mutant only Windows tells apart needs no ruling by hand. Each leg has its
own cap, and either leg's cut leaves the run unfinished while it leaves a mutant without a verdict. The gate's docstring in `tools/mutation_gate.py` gives the
details.

## Contract files

A change to any of these is a contract change, raises the release level, and is named under `## Upgrade note` in the
pull request body (the Versioning section of [releasing.md](releasing.md) holds the contracts and levels):

- `MANIFEST_VERSION` and `OLDEST_READABLE_VERSION` in `deployer/manifest.py`;
- a `required_vars` list under `deploy-meta/`;
- a schema under `skills/ejryan89-code-review-core/references/`, or a format table in
  `docs/code-review-operations-contract.md`, among them the code-review configuration file's format and the reviewer
  manifest format;
- a skill directory name under `skills/`, or a shipped skill's arguments, status lines, or exit codes, named as the
  `Contract:` field in [upgrade-notes.md](upgrade-notes.md) says;
- a tool floor in `deployer/tools.py`: `MINIMUM_PYTHON`, which it imports from ejryan89-skill-core's `python_floor.py`, or a tool's `minimum`.
- a provider-specific PDF tool floor in `skills/ejryan89-skill-core/scripts/pdf_tool.py`, referenced by the catalogue's
  `provider_minimum`, so a change to one changes the pdftotext floor in `deployer/tools.py` too, and the entry names
  both.

The upgrade-notes check in `tests/validation/upgrade_notes.py` compares every item above except the arguments, the
status lines, and the exit codes, which no file holds, in the working tree with two commits: the commit where `HEAD`
meets `origin/main`, against which the differences are the pull request's own changes, and the last tag. Each item the
pull request changes is named in backticks under `- Contract:` in the pull request's own entry, the body's given with
`--pr-body` and otherwise one in the branch's commit messages since that commit, even when an entry merged since the
tag already names it: that entry covers the earlier change, and the release notes tell a user of each one, so an entry
whose `Contract:` is `none` or names another item fails. An item that differs only from the tag is named by any
upgrade note since the tag. With no release tag reachable from `origin/main`, nothing has been released, so only the
comparison with the merge-base commit runs. A value in a Python file compares as the literal it holds, followed
through each name, in whatever scope binds it, and each import to the module the checkout holds, so an indirection
cannot hide a change; a value the check cannot follow to a literal, such as a name bound twice or updated in place,
a parameter, a call, or a relative import, fails it, naming the file and the expression. The check also fails while this list or the
Versioning section of [releasing.md](releasing.md) leaves out a file or directory it reads.

## Pull requests

A pull request's title becomes its squash commit's title, so `main`'s history reads by the titles. The title opens
with a type, an optional scope in parentheses, a colon, and a space, as in `fix(deployer): ...`:

- `feat` adds or extends a capability;
- `fix` corrects a defect;
- `docs` changes documentation only;
- `test` adds or changes tests only;
- `refactor` changes structure without changing behavior;
- `chore` is upkeep that changes no behavior, such as a rename or a recorded table;
- `ci` changes a workflow;
- `build` changes the development dependencies or the deployment prerequisites.

The type agrees with the worktree's branch kind when the kind is one of them, so the title check holds the type only
on a `<type>/<name>` branch; on a branch a runtime named, such as `claude/<name>`, the author alone holds it. A title carries no `!` and the body no
breaking-change footer: the Level under `## Upgrade note` is the one statement of a release level. Validation's title
check, in `tests/validation/pull_request_title.py`, reads the title from `--pr-title <file>` locally and from the pull
request in continuous integration. It also refuses a title holding a closing keyword before the start of an issue
reference, since the squash commit carries the title and GitHub closes the issue it names.

The body names every issue the change resolves, each in its own `Closes #<number>` line. The project board moves an
issue by that line, and an issue a change resolved without one stays open. GitHub closes an issue a closing reference
names anywhere in the body, so the closing-line check, in `tests/validation/pull_request_body.py`, refuses every other
line that holds one: in prose, in a code span or a code block, in a comment the author wrote, as a list item, or beside
a second reference or other text, and a line that opens with a closing keyword before a reference that names no issue,
such as `Closes #abc`. A `Closes #<number>` line of its own passes wherever the rendered body shows it, as do the
template's bare `Closes #` and the template's own comments, which are its guidance, not the author's. One inside a
comment the author wrote or a fenced or indented code block is refused as hidden: the squash commit carries it, so its
issue closes on merge, but GitHub links no reference it does not render, and the project board, which moves an issue
by that link, never sees the close. The check
and the title check read through ejryan89-skill-core's `closing_references`, the reader `implement-change`'s
`pull_request.py check` shares, so a title and a body its check passes are ones these checks pass, and that module's
docstring names the spellings none of them sees. Reword an example that is not meant to close its issue without the
keyword. The check reads the body from `--pr-body <file>` locally and the pull request in continuous integration, and
passes without one.

A change a user who updates meets, every [contract change](#contract-files) included, states it under
`## Upgrade note` in the body, in the shape [upgrade-notes.md](upgrade-notes.md) gives, and never in that file: the
squash merge carries the body into `main`, and the release's notes are written from it. A shipped skill's arguments,
status lines, and exit codes are the contract items no check compares, so a change to them owes the note with nothing
to catch its absence; the `Contract:` field in [upgrade-notes.md](upgrade-notes.md) says how the entry names them.

A `fix` pull request names its sibling search, on a line of the body that opens with `Siblings:`: the search run for
the same construct elsewhere, as the pattern of the [lessons catalogue](lessons.md) the defect violated, whose
**Search for** forms are the search, or the pattern the fix adds, and the scope searched, and the outcome for each
hit, fixed here, filed as #N, or not a sibling and why; a sibling filed as #N is a bug written from the bug template,
its `## Introduced` section filled as the template's comment asks and filed with `--label bug` and the origin label
that comment names, since `--body-file` applies none of the template's labels. A fix that reaches one instance of a construct
leaves its twin wrong, and the author, with the code in hand, is the one placed to look. A sibling whose fix is
mechanical, the same flawed form in another place, is fixed in the same pull request; one whose fix changes a design or
needs a larger rework is filed as an issue of its own. It is the author's judgment,
never an automated result, and no check reads it: `review-repository`'s `sibling-search` reviewer holds the search
against a change to a script.

A fix stays narrow. It adds no allowance: whatever lets more through, a read allowance, a narrower refusal, or a
reader learning a new form, is a change of its own, with its own adversarial check. It states whether it fails open or
closed, with a test for each, and fails closed by default at a trust boundary or a write. A reader of another
program's language, such as the Bash grammar, the PowerShell reader, or a command reader, keeps the
forms it reads and refuses the rest; it learns a new form only when a skill this repository ships writes that form, and
any other crafted form is a stated limit in its contract. [Decisions](design.md#decisions) gives the reasons.

A stated limit, a known gap that a contract, a docstring, or a document records, describes only a case where the step
refuses or fails closed. A gap that gives a wrong result on the real inputs the step exists to judge, such as a double
count, a lost or replaced line, a result accepted that should be refused, or a figure inflated or short, is a defect:
the pull request that finds it fixes it or files it as a bug, never writes it down as a limit, and no test asserts the
wrong value. A check's or a guard's miss of a crafted form no repository code writes stays an allowed stated limit, as
the paragraph above says: a Bash, PowerShell, or Python form a validation policy or a command reader leaves unread, or a
closing-reference spelling `closing_references` names as one it does not see.

A gap the change itself introduces or exposes, such as a line a script newly prints that its `SKILL.md` does not name,
a document its rename leaves stale, or a test its new branch lacks, is fixed in the same pull request, even when that
costs an `evaluate-skill` run or an audit; only a finding outside the change's own reach becomes a follow-up issue.
`review-repository`'s reviewers flag a limit, a docstring, or a test that records or asserts a wrong result, and a
follow-up issue the body names for a gap the change itself made. [Decisions](design.md#decisions) gives the reasons.

A `fix` pull request also fills the body's `## Forms considered` section, which the template holds: the construct the
fix corrects and the catalogue its spellings come from, such as builtins, options, binding modes, import forms,
keywords, exit codes, or keys, with a decision for each entry, read, refused, or out of scope and why, an out-of-scope
entry also named in the contract's or policy's limits; the other callers of the helper it changes and the other
skills, shells, or modules holding the same construct; the lessons pattern and what its **Search for** found; and the
regression test that fails with the fix reverted. For a construct among the catalogues the module reading it lists in
its `CATALOGUE_TESTS`, the test listed already holds every entry decided, so the section names that test and the
entries the fix moves rather than the whole catalogue, and `implement-change`'s fix brief lists those catalogues for
the files it names; any other construct, another table of the same module included, is listed by hand. A fix that
closes the spellings its issue showed leaves the equivalent ones open, and the section is where the author shows the
whole family was weighed. Any other type keeps the template's `None`. The forms-considered check, in `tests/validation/pull_request_body.py`, reads the section through
ejryan89-skill-core's `forms_considered.py`, the reader `implement-change`'s `pull_request.py check` shares, so a fix
body its check passes is one this check passes; it holds the section's shape,
never its judgment: it refuses a body whose title is a `fix`, or with no title, whose branch is a `fix/<name>` one, when
the section is missing, empty, a filler such as `None` or `TBD`, or still the template's placeholder, and reads nothing
else in it. It reads the section as GitHub renders it: the heading is `## Forms considered` written with hashes, so a
setext `Forms considered` underlined with `---` reads as missing, as does `##<TAB>Forms considered`, since the heading is
read with spaces after its hashes, and the section ends at the next first- or
second-level heading GitHub shows, whether written with hashes, underlined, or in HTML. A comment GitHub hides, one
that opens a block left unclosed running to the end of the body, and text that renders as nothing, such as an empty
tag, `&nbsp;`, or a zero-width space, count as no text, while a `<!--` inside a paragraph that ends before any `-->`
is text GitHub shows.

`review-prs` reviews each pull request with `review-repository`, once the machine's code-review configuration names
it, as "Configure" in that repository skill says. On each tick the shepherd starts the review once for each admitted
pull request whose head is in step, not in conflict, with a check neither red nor missing, and covered by no review
([An orchestrator and a shepherd](parallel-sessions.md#an-orchestrator-and-a-shepherd)). That is not every head: one
that turns green and merges between two ticks, every head while the archive cannot be read, and one whose review fails
twice may never be reviewed, so a pull request that reaches a trust-boundary route is not sure to have a record. It
arms auto-merge first, and auto-merge waits only for the required checks, so the review may land after the pull request merged. An author who
wants the report before the merge runs `review-prs --pull` first; its record then covers that head on the base it read, since a review is its head, its base, and its version, so a retarget to another base can make it due again. The result is the review record `review-prs` writes in
the configured archive, which `review-insights` and `update-pr-dashboard` read. It is reported to the orchestrating
session and the pull request's owner, never posted on the pull request by the shepherd: text posted on a public pull
request first passes `python -B tools/private_scan.py --terms '<list>' --file '<file>'`, which needs the maintainer's
private-term list, so the orchestrating session relays the findings and posts any public summary itself after that scan
prints `CLEAN`. A contributor who keeps no list owes no scan. The review is report-only: no finding or verdict holds, disarms, or
blocks a merge.

The author answers the report. A SHOULD FIX needs a disposition: fixed, which the pull request's next review judges
`addressed`, or not applicable, recorded with its reason through `flag-review-finding` against that finding. A MUST
FIX is answered the same way while its kind is report-only, and a SUGGESTION needs no answer.

A pull request that reaches a trust boundary is also read by Codex, a reviewer of a second model family, beside its
adversarial check: headless and read-only in a throwaway clone, as [Outside review](releasing.md#outside-review) runs
it. Its findings are answered as a review's are.

A kind of finding is one of the reviewer manifest's `finding_categories`, and its acceptance rate is read from a
`review-insights` report over this repository: the `REVIEWER` rows of that category's `RECOMMENDATION` count the
findings a later review judged `addressed` and those `flagged` through `flag-review-finding`, and the rate is the
addressed findings over both. These rules move a kind:

- A kind's MUST FIX findings are promoted to blocking once a report spanning at least 30 days shows at least 10 of
  them answered, addressed or flagged, at a rate of at least 90%.
- A blocking kind is demoted to report-only when a later report shows its rate below that bar, or when the
  maintainer judges one of its flagged findings a false positive that blocked a merge.
- Each promotion and each demotion is the maintainer's approval, in a pull request of its own that cites the report
  and changes the blocking kinds below. The first promotion also makes the shepherd hold a pull request whose latest
  review leaves a MUST FIX of a blocking kind open, and leave each head unarmed until a review covers it, since a hold
  cannot undo a merge that already landed.
- SHOULD FIX findings never block, and suggestions never block. A new kind of finding starts as an experiment: its
  reviewer's profile asks for it as a SUGGESTION until a report shows how often it is accepted.

Blocking kinds: none.

A pull request that returns a file to its state before a commit on `main` reverts that commit's change to it, and
validation's silent-revert check, in `tests/validation/silent_reverts.py`, names each such file with the commit and
its pull request. A branch left behind, or a conflict resolved by taking the branch's side of a file it never set out
to change, carries such a revert unseen. The check compares each changed file's content with its versions on `main`'s
first-parent line, from the tip back to `COMMITS_BEFORE_MERGE_BASE` commits before the branch's merge base, and judges
a branch that merged `origin/main` in by what it holds. A file the branch deletes is never a revert. One it adds is
judged like any other, so it is named when it equals the file as it stood before any commit in that span changed or
deleted it, the newest such commit with it: a file brought back as it stood at its deletion names the deletion, and
one equal to an earlier version names the change that replaced that version. A deliberate revert is declared on a
line of the body of its own, optionally as a list item, outside an HTML comment and a code block, as
``Reverts `<path>` to its state before <commit>``, with seven or more hexadecimal digits of the commit the check
names. A declaration is read only as a line of its own or a `-` or `*` list item, so a `+` or numbered item is not read,
and a line that starts with a declaration is read as one whatever follows it. The check reads the body from
`--pr-body <file>` locally, otherwise the branch's commit messages, and the pull
request in continuous integration.

A pull request that changes a record under `tests/fixtures/reader-outputs/`, what `tools/reader_outputs.py` recorded a
hand-written reader returning on its forms, says why each output it moves is right, on a line of the body of its own,
optionally as a list item, outside an HTML comment and a code block, as ``Reader output `<module.function>`: <why>``,
naming the reader the record is named for, with a reason after the colon. Validation's reader-output check, in
`tests/validation/pull_request_body.py`, names each changed record no such line explains, comparing the branch with
its merge base with `origin/main`, and reads the body only when one is given, from `--pr-body <file>` locally and the
pull request in continuous integration.

**Revert, don't stack.** When a defect's `## Introduced` names a fix merged into `main` that no release tag holds yet,
the change that fixes the defect does not patch on top of that fix. It starts the redo from the code as it stood
before the fix: `git revert -n '<commit>'`, keeping only the files the defect lies in and restoring the rest, then
redoes the fix with both the original defect and the regression covered, since a patch on a patch is how one fix's
regression becomes the next one's. Pull requests are squash-merged, so what counts is where the redo starts, not a
revert commit of its own. Before reverting, list the later commits to those files, since reverting the fix must not
undo them. A ``Reverts `<path>` to its state before <commit>`` line is written only for a file whose final state
equals its state before the fix, which the silent-revert check above names, and is then required; any other file
needs none. A fix a release already holds, or a revert that would undo more than the defect's area or a later commit,
is raised with the user before anything is reverted. The `implement-change` skill names the commands that check
each of these.

A pull request that closes an issue a known failure of the malformed-input suite still names, in
`tests/malformed_input/known_failures.json`, that `PENDING` in `tests/malformed_input/readers.py` still names for a
reader owed its table entry, or that a fault driver's `refusal_gaps` in `tests/malformed_input/faults_*.py` still names
for a run owed its refusal line, is refused by the known-failure closing check, in `tests/validation/known_failures.py`:
the issue would close while that work is undone. It reads every closing reference, through ejryan89-skill-core's
`closing_references`: `close`, `fix`, or `resolve`, in any of their forms, before `#<number>`, `GH-<number>`,
`<owner>/<repo>#<number>` naming this repository, or the URL of the issue or of a pull request, and the spellings of
them GitHub's pages leave open, which that module's docstring names with what it does not see. It reads the title and the body alike, HTML
comments included: the squash commit carries the title and the body as written, comments and all, and GitHub closes
an issue a commit message on the default branch names, so a reference hidden from the rendered body still closes its
issue. It reads them from `--pr-title <file>` and `--pr-body <file>` locally and the pull request in continuous
integration, and passes when neither is given. The pull request that does the work removes the
entry, which the suite then requires, and closes the issue. A run of its own,
`python -B tests/known_failure_issues.py`, which loads no policy module but `tests/validation/known_failures.py`, whose
query it runs, asks GitHub, through gh, whether each issue the known
failures, `PENDING`, and the fault drivers' `refusal_gaps` name is an open issue, and fails one that is not, one that is
a pull request, or one gh cannot answer about; it asks nothing while every one of them is empty. Continuous integration runs it in a job of its own on every run, the one job whose command is given the
run's read-only token, so no suite holds the token; locally it needs gh signed in only while an entry exists.

Before `gh pr create`, run `git fetch origin main` and `git rebase origin/main`: onto `origin/main`, not the local
`main`, which is only as fresh as the hub's last pull. The branch is unpublished, so the rebase rewrites nothing anyone
has. Then push it under its own name with `git push -u origin HEAD`. While the pull request is open, merge
`origin/main` into it before pushing more commits, and never rebase or force-push it. `gh pr update-branch` is one way
to make that merge; it moves the remote branch, so pull before the next push. If a push is rejected, fetch and inspect
the remote branch before anything else: the maintainer may have updated it.

Open the pull request as a draft, with `gh pr create --draft`, as the `implement-change` repository skill's `open` does,
so `Validation` runs on each push and the `Mutation` workflow does not. When its review clears, the maintainer, or the
session governing the work, marks it ready with `gh pr ready <number>` and arms it in the same step, so the gate runs
once, while the last `Validation` run does. A push after that which changes a module the gate mutates gets the gate
again: mark the pull request a draft and ready again, with `gh pr ready <number> --undo` and then `gh pr ready
<number>`. A push that only merges the base or changes documents does not need it. Each surviving mutant the summary
names is ruled on once the gate has run, before the merge or after it, and a run the merge cancels leaves none to rule
on, as [Validation](#validation) says: copy no result into the pull request.

## Documentation

Each fact has one owner; update the owner in the same change.

| Document | Owns |
|---|---|
| `CLAUDE.md` | Architecture, safety rules, validation and pull request rules for every agent runtime, each stated once with a pointer to the section that holds how it is enforced. |
| `docs/design.md` | Why the repository is built as it is: the trust model, the invariants, and each decision with its reason and source, and what was declined. |
| `docs/skills.md` | Each skill's reference. Generated blocks come from `python tools/skill_reference.py --write`. |
| `README.md` | The "Included skills" table and the front-door summary. |
| `docs/adding-a-skill.md` | The skill contract. |
| `docs/adding-a-runtime.md` | The steps to add an agent runtime, the evidence each needs, and the places no check asks for. |
| `docs/parallel-sessions.md` | Worktrees and the hub-state check. |
| `docs/releasing.md` | Versioning, contracts, and the release procedure. |
| `docs/code-review-operations.md` | Code-review configuration and records. |
| `docs/dotnet.md` | What the `dotnet` bundle's skills share: its selection, the projects they see, and their requirements. |
| `docs/installation.md`, `docs/recovery.md` | Install, update, and recovery. |
| `docs/setting-up-a-machine.md` | The order a new machine's setup follows and the Windows conditions it meets on the way; the install commands stay with their owners. |
| `docs/codex-support.md`, `docs/copilot-support.md` | Per-runtime support. |
| `.github/CONTRIBUTING.md` | The contributor path from a clone to a merged pull request, and the full account of the Python format, lint, and type checks (`CLAUDE.md` keeps the rules a session acts on). |
| `.github/SECURITY.md` | The supported line, how to report a vulnerability, the disclosure policy for advisories, and the security-sensitive areas. |
| `docs/dependency-updates.md` | Every pin and floor: where it is declared, how it is updated and reviewed, and the check that holds it. |
| `docs/upgrade-notes.md` | What each release changes for an installation, one entry per change a user meets, written at release from each pull request body's `## Upgrade note`. |
| `docs/code-review-operations-contract.md` | The behavior the code-review skills promise to keep, and the formats of their records. |
| `docs/skill-evaluations.md` | The latest `evaluate-skill` result per skill and model, written by `python tools/skill_evals.py --write`. |
| `docs/lessons.md` | The design patterns learned from defects and drift found after merge, and the prompt patterns learned from agents set right because a prompt left something out: each rule, the prompt it concerns, the mechanism that applies it, the guard that refuses a violation or why none can yet, and the forms to search for. |

## Model guidance

The strongest model plans, and implements, a change in any of these areas, because a subtle error there passes tests
and ships:

- rendering and token substitution into Bash, PowerShell, JSON, or YAML, and quoting;
- trust boundaries: the configuration parser, ownership, journaled rollback, locking, and backups;
- the code-review pipeline and its records;
- any contract file above.

A balanced model suffices for a concrete plan that follows an existing pattern, such as a new tool test, a
documentation change, or a skill whose scripts and tests mirror an existing one. The cheapest model suits a fully
specified mechanical edit whose test already exists.

## Shared code

Shared code has one home. A module that more than one of the skills, the deployer, and `tools/` need lives in
`skills/ejryan89-skill-core/scripts`, and each imports it from there; never copy it. [Validation](adding-a-skill.md#validation)
in the skill contract states how each part reaches it and what validation holds.

A change that routes existing call sites through a shared helper first pins each site's current output against a
literal: the bytes it writes, the key it compares, or the line it prints. It then converts the site, and the pin stays.
A conversion that changes a site's output on purpose says so beside that site's test. Without the pin, nothing holds
what the site produced before, so a conversion that changed it passes, and each site's arguments survive the mutation
gate. Whether a test pins a site's output is a judgment, so no validation policy holds this: `review-repository`'s
`untested-changes` reviewer does, and the [lessons catalogue](lessons.md) records it as a pattern.
