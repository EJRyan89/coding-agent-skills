<!-- The title opens with its type, an optional scope, a colon, and a space, as in "fix(deployer): ...", with no "!";
     "Pull requests" in docs/implementing-changes.md lists the types. Name each issue this pull request resolves in a
     Closes #N line of its own, and delete the line when it resolves none. -->
Closes #

<!-- The problem and the chosen behavior, in a paragraph. Say why, not only what. -->

## Changes

<!-- One bullet per notable change, with the files or components it touches. A file this pull request returns to
     its state before a commit on main is a revert, which validation fails unless a line of its own declares it:
     Reverts `<path>` to its state before <commit>
     with seven or more hexadecimal digits of the commit validation names. A change that moves a reader's recorded
     output under tests/fixtures/reader-outputs/ says why each move is right on a line of its own for each record,
     which validation requires whatever the title's type:
     Reader output `<module.function>`: <why each move is right> -->

-

## Forms considered

<!-- For a pull request titled `fix`, replace "None" with the forms the fix weighed, in the author's own words:
     - the construct the fix corrects, and the catalogue its spellings come from, such as builtins, options, binding
       modes, import forms, keywords, exit codes, or keys, with a decision for each entry: read, refused, or out of
       scope and why, an out-of-scope entry also named in the contract's or policy's limits; for a construct among
       the catalogues the module reading it lists in CATALOGUE_TESTS, name the test listed and the entries the fix
       moves instead;
     - the other callers of the helper it changes, and the other skills, shells, or modules holding the same
       construct, each checked;
     - the pattern of docs/lessons.md the defect violated and what its Search for forms found;
     - the regression test that fails with the fix reverted.
     Validation fails a fix whose section is missing, empty, or still this placeholder. Any other type keeps "None". -->

None

## Implications

<!-- User-visible, compatibility, or security implications, such as a new configuration value, a changed
     command, a manifest change, or a trust boundary that moved. Write "None" when there are none. -->

## Upgrade note

<!-- What this change asks of a user who updates, written here and never in docs/upgrade-notes.md: the squash
     commit carries this body into main, and tools/release_notes.py writes each release's notes from it. Give one
     entry per change a user meets, in this shape, and keep "None" only when there is none. Validation fails while a
     contract item this pull request changes is named by no entry here, whatever an earlier entry names;
     docs/upgrade-notes.md describes each field.

### What changed, as a user meets it

- Level: patch, minor, or major, from the Versioning section of docs/releasing.md, and why.
- Contract: each changed contract item in backticks, as validation names it, or none.
- User action: what the user must do after updating, or none.
-->

None

## Validation

- [ ] The local checks "Validation" in `docs/implementing-changes.md` names for the touched files pass, with no skipped prerequisites; the `Validation` check runs every suite, or the subset the runner selects when the change is documentation-only
- [ ] Regression coverage added or updated for every behavior change; for a fix, each regression test was written first and seen failing on the unfixed code, or a line below says why not
- [ ] Siblings: for a `fix`, a line below that opens with `Siblings:` names the search for the same construct elsewhere, the pattern of `docs/lessons.md` the defect violated, whose **Search for** forms are the search, or the pattern this change adds, and the scope searched, and each hit's outcome: fixed here, filed as #N, or not a sibling and why ("Pull requests" in `docs/implementing-changes.md`)
- [ ] For a change to skill paths, `allowed-tools`, runtime adapters, or agents, the `runtime-canary` lines are below, with each runtime's version and any `SKIPPED` or `NOTHING_CHECKED` reason
- [ ] For a change to a skill's prompt, description, model guidance, or reviewer instructions, each `evaluate-skill` run `change_skill.py gates` owes is cited below with its table, and `docs/skill-evaluations.md` holds its result
- [ ] For a skill change, `audit-skill` audited each skill whose audit `change_skill.py gates` owes, from the source tree with no MUST FIX left; any SUGGESTION left is named below with why, and so is each changed skill no audit ran on ("Audit the cost" in `.claude/skills/change-skill/SKILL.md`)
- [ ] For a contract change, an entry under `## Upgrade note` above names each changed contract item
- [ ] Each surviving mutant the `Mutation gate` job's summary names on a changed line, where the mutation alters behavior a caller relies on, is killed by a new test or named as equivalent once the gate has run, before the merge or after it, and you copy no result into the pull request: the gate runs when the pull request is marked ready, a merge cancels a run still going, which leaves none to name, and its summary is the record of the head it names
- [ ] Documentation updated in this change
- [ ] Diff reviewed for personal paths, organization names, credentials, and generated artifacts

<!-- List anything that could not be run, and why. Continuous integration runs every suite on every push, the
     merge of the base branch included, and on a pull request that is not documentation-only, so bringing the branch
     current needs no local rerun. -->
