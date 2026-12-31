#!/usr/bin/env bash
set -Eeuo pipefail

# update.sh's usage, and the main channel over a clone in each state, before any release is tagged.
# test_update_fixture.sh makes the fixture and the helpers every update.sh suite shares.
# shellcheck source=skills/update-coding-agent-skills/scripts/test_update_fixture.sh
source "$(dirname "$0")/test_update_fixture.sh"

# Usage errors: the wrong number of arguments, on stderr with exit 2.
begin_case 'usage errors'
run_subject
expect_status 2 "no argument"
[ -z "$OUTPUT" ] || fail "no argument: usage went to stdout: $OUTPUT"
grep -q "^usage: update.sh" "$FIXTURE/stderr" || fail "no argument: usage text missing"
run_subject "$FIXTURE" main --cross-major extra
expect_status 2 "an extra argument"
run_subject "$FIXTURE" main --unpin --unpin
expect_status 2 "a repeated option"
run_subject "$FIXTURE" main --cross-major --unpin extra
expect_status 2 "five arguments"
# The configured channel is required and is release or main, and --channel takes one of the two, once.
for ARGUMENTS in "" "--cross-major" "beta" "Main" "main --channel" "main --channel beta" "release --channel main --channel main" \
  "main --channel --unpin" "--channel main"; do
  read -r -a SPLIT <<<"$ARGUMENTS"
  run_subject "$FIXTURE" "${SPLIT[@]}"
  expect_status 2 "channel usage '$ARGUMENTS'"
  [ -z "$OUTPUT" ] || fail "channel usage '$ARGUMENTS': usage went to stdout: $OUTPUT"
done

# A path that is not a clone is a named failure, not a usage error, with or without a deploy.py in it: the update reads
# deploy.py from main's tree, never from the folder.
begin_case 'not a clone'
PLAIN="$FIXTURE/plain dir (no git)"
mkdir -p "$PLAIN"
export GIT_CEILING_DIRECTORIES="$FIXTURE"
run_subject "$PLAIN" main
expect_failed "FAILED cannot read $PLAIN as a git repository: fatal: not a git repository" "directory without deploy.py"
expect_nothing_run "directory without deploy.py"
cp "$SEED/deploy.py" "$PLAIN/deploy.py"
run_subject "$PLAIN" main
unset GIT_CEILING_DIRECTORIES
expect_failed "FAILED cannot read $PLAIN as a git repository: fatal: not a git repository" "not a repository"
expect_not_deployed "not a repository"

# An up-to-date clone deploys without moving, even when untracked files are present.
begin_case 'up to date'
new_clone
printf 'scratch\n' >"$CLONE/untracked.txt"
run_subject "$CLONE" main
expect_status 0 "up to date"
expect_first_line "UP_TO_DATE $(head_of "$CLONE" HEAD)" "up to date"
expect_deployed "up to date"
grep -qx "fake deploy ran" <<<"$OUTPUT" || fail "up to date: deploy output was not shown"
[ "$(printf '%s\n' "$OUTPUT" | tail -n 1)" = "DEPLOYED" ] || fail "up to date: missing DEPLOYED"

# A clone behind origin is fast-forwarded, lists the pulled commits, then deploys.
begin_case 'behind'
new_clone
BEFORE=$(head_of "$CLONE" HEAD)
publish "first change"
publish "second change"
run_subject "$CLONE" main
expect_status 0 "behind"
AFTER=$(head_of "$CLONE" HEAD)
[ "$AFTER" = "$(head_of "$SEED" HEAD)" ] || fail "behind: clone was not fast-forwarded"
expect_first_line "UPDATED $BEFORE..$AFTER" "behind"
grep -q "first change" <<<"$OUTPUT" || fail "behind: pulled commit missing"
grep -q "second change" <<<"$OUTPUT" || fail "behind: pulled commit missing"
expect_deployed "behind"

# A signed commit pulled into a clone whose own configuration sets log.showSignature is listed on its one line, as git
# lists it without the setting: the signature check's lines would split the commit's line in two. The signature is an
# SSH one that the program named here, which does not exist, never checks, so git reports on it without running one.
begin_case 'behind, signed'
new_clone
git -C "$CLONE" config log.showSignature true
git -C "$CLONE" config gpg.ssh.program "$FIXTURE/no program here"
printf '%s\n' "signed change" >>"$SEED/notes.txt"
git_quiet -C "$SEED" add notes.txt
SIGNED=$(printf 'tree %s\nparent %s\nauthor a <a@example.invalid> 1700000000 +0000\ncommitter a <a@example.invalid> 1700000000 +0000\ngpgsig -----BEGIN SSH SIGNATURE-----\n U1NIU0lH\n -----END SSH SIGNATURE-----\n\nsigned change\n' \
  "$(git -C "$SEED" write-tree)" "$(git -C "$SEED" rev-parse HEAD)" | git -C "$SEED" hash-object -t commit -w --stdin)
git_quiet -C "$SEED" update-ref refs/heads/main "$SIGNED"
git_quiet -C "$SEED" push origin main
grep -q "No signature" <<<"$(git -C "$CLONE" fetch -q origin && git -C "$CLONE" log -1 --oneline origin/main 2>/dev/null)" ||
  fail "behind, signed: the clone's setting shows no signature check, so the case tests nothing"
run_subject "$CLONE" main
expect_status 0 "behind, signed"
LISTED=$(git -C "$SEED" log -1 --no-show-signature --oneline --no-decorate "$SIGNED")
[ "$OUTPUT" != "${OUTPUT#*$'\n'"$LISTED"$'\n'}" ] || fail "behind, signed: '$LISTED' is not listed on its own line: $OUTPUT"
! grep -q "No signature" <<<"$OUTPUT" || fail "behind, signed: the signature check was listed as a commit: $OUTPUT"
expect_deployed "behind, signed"

# A clean clone on another branch is switched to main before the fast-forward, and stays there.
begin_case 'other branch'
new_clone
git_quiet -C "$CLONE" checkout -b topic
publish "third change"
run_subject "$CLONE" main
expect_status 0 "other branch"
[ "$(git -C "$CLONE" branch --show-current)" = "main" ] || fail "other branch: not switched to main"
[ "$(head_of "$CLONE" HEAD)" = "$(head_of "$SEED" HEAD)" ] || fail "other branch: main not fast-forwarded"
expect_deployed "other branch"

# A clone left on a branch whose deploy.py is not main's, as another author's pull request checked out to look at it,
# never runs that deploy.py: the pin is read with main's, and the deployment runs main's after the switch.
begin_case "branch's deployer"
new_clone
checkout_branch_deployer topic
publish "change over a branch's deployer"
run_subject "$CLONE" main
expect_status 0 "branch's deployer"
expect_main_deployer "branch's deployer"
[ "$(git -C "$CLONE" branch --show-current)" = "main" ] || fail "branch's deployer: not switched to main"
[ "$(head_of "$CLONE" HEAD)" = "$(head_of "$SEED" HEAD)" ] || fail "branch's deployer: main not fast-forwarded"
expect_deployed "branch's deployer"

# The release channel reads the pin the same way; here it stops after the fetch, as no release is tagged yet.
begin_case "branch's deployer on the release channel"
new_clone
checkout_branch_deployer topic
run_subject "$CLONE" release
expect_status 1 "branch's deployer on the release channel"
expect_first_line "NO_RELEASE" "branch's deployer on the release channel"
expect_main_deployer "branch's deployer on the release channel"
[ "$(git -C "$CLONE" branch --show-current)" = "topic" ] || fail "branch's deployer on the release channel: switched"

# A clone with no local main yet reads the pin with origin/main's deploy.py as the clone last fetched it.
begin_case "branch's deployer without local main"
new_clone
checkout_branch_deployer topic
git_quiet -C "$CLONE" branch -D main
publish "change over a branch's deployer without local main"
run_subject "$CLONE" main
expect_status 0 "branch's deployer without local main"
expect_main_deployer "branch's deployer without local main"
[ "$(git -C "$CLONE" branch --show-current)" = "main" ] || fail "branch's deployer without local main: not on main"
expect_deployed "branch's deployer without local main"

# Main is looked up by its full name exactly: with no local main, git's lookup rules would resolve refs/heads/main to a
# branch whose own name is refs/heads/main (refs/heads/refs/heads/main), as a pull request's head branch of that name
# checks out, or to a tag so named (refs/tags/refs/heads/main), and take its tree, the branch's, for main's. The check
# for a diverged main looks it up the same way, so the branch, which has a commit origin/main lacks, is no diverged
# main: the checkout creates main from origin/main, and the update deploys.
begin_case "branch named refs/heads/main without local main"
new_clone
checkout_branch_deployer refs/heads/main
git_quiet -C "$CLONE" branch -D main
run_subject "$CLONE" main
expect_status 0 "branch named refs/heads/main without local main"
expect_main_deployer "branch named refs/heads/main without local main"
[ "$(git -C "$CLONE" rev-parse --symbolic-full-name HEAD)" = "refs/heads/main" ] ||
  fail "branch named refs/heads/main without local main: not on main"
expect_deployed "branch named refs/heads/main without local main"

begin_case "tag named refs/heads/main without local main"
new_clone
checkout_branch_deployer topic
git_quiet -C "$CLONE" tag refs/heads/main
git_quiet -C "$CLONE" branch -D main
run_subject "$CLONE" main
expect_main_deployer "tag named refs/heads/main without local main"

# The runs that stop after the pin is read never run the branch's deploy.py either: an origin that cannot be reached
# (FETCH_FAILED), a main with commits origin/main lacks (NOT_FAST_FORWARD), and a fetch the clone cannot take (FAILED).
begin_case "branch's deployer, fetch failed"
new_clone
checkout_branch_deployer topic
git_quiet -C "$CLONE" remote set-url origin "$FIXTURE/missing.git"
run_subject "$CLONE" main
expect_status 1 "branch's deployer, fetch failed"
expect_first_line "FETCH_FAILED" "branch's deployer, fetch failed"
expect_main_deployer "branch's deployer, fetch failed"
expect_not_deployed "branch's deployer, fetch failed"

begin_case "branch's deployer, diverged"
new_clone
git_quiet -C "$CLONE" commit --allow-empty -m "local work"
checkout_branch_deployer topic
publish "change over a diverged main"
run_subject "$CLONE" main
expect_status 1 "branch's deployer, diverged"
expect_first_line "NOT_FAST_FORWARD" "branch's deployer, diverged"
expect_main_deployer "branch's deployer, diverged"
[ "$(git -C "$CLONE" branch --show-current)" = "topic" ] || fail "branch's deployer, diverged: branch switched"
expect_not_deployed "branch's deployer, diverged"

begin_case "branch's deployer, failed"
new_clone
checkout_branch_deployer topic
publish "change behind a stale lock over a branch's deployer"
mkdir -p "$CLONE/.git/refs/remotes/origin"
: >"$CLONE/.git/refs/remotes/origin/main.lock"
run_subject "$CLONE" main
expect_failed "FAILED remote_refs.py fetch failed: error: cannot lock ref 'refs/remotes/origin/main'" \
  "branch's deployer, failed"
expect_main_deployer "branch's deployer, failed"

# A clone with neither main nor origin/main has no main to read the pin with, so nothing runs, and the stop names the
# step past it.
NO_MAIN="FAILED cannot read the pin with main's deploy.py: the clone has neither refs/heads/main nor"
NO_MAIN+=" refs/remotes/origin/main; run 'git fetch origin refs/heads/main:refs/heads/main' in the clone, whose"
NO_MAIN+=" origin must be the repository it was cloned from, then retry"
# The step works as printed, and the retry deploys, in a clone whose refspec takes every branch and in a clone of one
# other branch, whose refspec makes no origin/main and lets no branch track one.
for branch in "*" topic; do
  begin_case "no main to read the pin with, refspec for $branch"
  new_clone
  checkout_branch_deployer topic
  git_quiet -C "$CLONE" config --replace-all remote.origin.fetch "+refs/heads/$branch:refs/remotes/origin/$branch"
  git_quiet -C "$CLONE" branch -D main
  git_quiet -C "$CLONE" update-ref -d refs/remotes/origin/main
  run_subject "$CLONE" main
  expect_failed "$NO_MAIN" "$CASE"
  [ "$OUTPUT" = "$NO_MAIN" ] || fail "$CASE: got: $OUTPUT"
  expect_nothing_run "$CASE"
  STEP=${OUTPUT#*run \'}
  STEP=${STEP%%\'*}
  (cd "$CLONE" && bash -c "$STEP" 2>/dev/null) || fail "$CASE: the step failed: $STEP"
  publish "change behind the step, refspec for $branch"
  run_subject "$CLONE" main
  expect_status 0 "$CASE, retried"
  expect_deployed "$CASE, retried"
  expect_main_deployer "$CASE, retried"
done
# The step names origin's branch in full, so a tag named main there, at another commit, never becomes local main.
begin_case "no main to read the pin with, a tag named main on origin"
new_clone
checkout_branch_deployer topic
git_quiet -C "$CLONE" branch -D main
git_quiet -C "$CLONE" update-ref -d refs/remotes/origin/main
git_quiet -C "$SEED" push origin "main~1:refs/tags/main"
run_subject "$CLONE" main
expect_failed "$NO_MAIN" "$CASE"
STEP=${OUTPUT#*run \'}
STEP=${STEP%%\'*}
(cd "$CLONE" && bash -c "$STEP" 2>/dev/null) || fail "$CASE: the step failed: $STEP"
[ "$(git -C "$CLONE" rev-parse refs/heads/main)" = "$(git -C "$UPSTREAM" rev-parse refs/heads/main)" ] ||
  fail "$CASE: local main is not origin's branch"
git_quiet -C "$SEED" push origin ":refs/tags/main"
# origin/main is looked up exactly too: a tag whose own name is refs/remotes/origin/main, at the branch's commit, which
# git's lookup rules would find for the absent refs/remotes/origin/main, never stands in for it.
begin_case "no main, a tag named refs/remotes/origin/main"
new_clone
checkout_branch_deployer topic
git_quiet -C "$CLONE" branch -D main
git_quiet -C "$CLONE" update-ref -d refs/remotes/origin/main
git_quiet -C "$CLONE" tag refs/remotes/origin/main
run_subject "$CLONE" main
expect_failed "$NO_MAIN" "no main, a tag named refs/remotes/origin/main"
[ "$OUTPUT" = "$NO_MAIN" ] || fail "no main, a tag named refs/remotes/origin/main: got: $OUTPUT"
expect_nothing_run "no main, a tag named refs/remotes/origin/main"

# deploy.py is read from main's tree, where the update runs it, never from the branch the clone was left on: a branch
# with no deploy.py, such as an orphan branch of documents, is switched from as any other branch is, and the update
# deploys from main.
begin_case "branch without deploy.py"
new_clone
git_quiet -C "$CLONE" switch --orphan docs
printf 'documents\n' >"$CLONE/README.md"
git_quiet -C "$CLONE" add README.md
git_quiet -C "$CLONE" commit -m "documents"
publish "change over a branch without deploy.py"
run_subject "$CLONE" main
expect_status 0 "branch without deploy.py"
expect_main_deployer "branch without deploy.py"
[ "$(git -C "$CLONE" branch --show-current)" = "main" ] || fail "branch without deploy.py: not switched to main"
[ "$(head_of "$CLONE" HEAD)" = "$(head_of "$SEED" HEAD)" ] || fail "branch without deploy.py: main not fast-forwarded"
expect_deployed "branch without deploy.py"

begin_case "branch without deploy.py on the release channel"
new_clone
git_quiet -C "$CLONE" switch --orphan docs
printf 'documents\n' >"$CLONE/README.md"
git_quiet -C "$CLONE" add README.md
git_quiet -C "$CLONE" commit -m "documents"
run_subject "$CLONE" release
expect_status 1 "branch without deploy.py on the release channel"
expect_first_line "NO_RELEASE" "branch without deploy.py on the release channel"
expect_main_deployer "branch without deploy.py on the release channel"
[ "$(git -C "$CLONE" branch --show-current)" = "docs" ] || fail "branch without deploy.py on the release channel: switched"

# A main whose tree holds no deploy.py is refused, naming main, before anything runs, though the branch the clone is on
# holds one; on either channel, and with no local main, naming origin/main as the clone last fetched it.
begin_case "main without deploy.py"
for CHANNEL in main release; do
  new_clone
  checkout_branch_deployer topic
  commit_deploy_py_as "$CLONE" refs/heads/main
  run_subject "$CLONE" "$CHANNEL"
  expect_failed "FAILED no deploy.py at the root of refs/heads/main in $CLONE" "main without deploy.py on $CHANNEL"
  expect_nothing_run "main without deploy.py on $CHANNEL"
  [ "$(git -C "$CLONE" branch --show-current)" = "topic" ] || fail "main without deploy.py on $CHANNEL: switched"
done

begin_case "origin/main without deploy.py and no local main"
new_clone
checkout_branch_deployer topic
git_quiet -C "$CLONE" branch -D main
commit_deploy_py_as "$CLONE" refs/remotes/origin/main
run_subject "$CLONE" main
expect_failed "FAILED no deploy.py at the root of refs/remotes/origin/main in $CLONE" \
  "origin/main without deploy.py and no local main"
expect_nothing_run "origin/main without deploy.py and no local main"

# The deployment runs deploy.py as the fast-forward leaves it, origin/main's after the fetch, so an origin/main that
# holds none is refused after the fetch and before the switch to main: the clone stays on its branch, and nothing is
# deployed.
begin_case "fetched origin/main without deploy.py"
new_clone
checkout_branch_deployer topic
WITHOUT_DEPLOYER="$FIXTURE/upstream without deploy.py.git"
git_quiet clone --bare "$UPSTREAM" "$WITHOUT_DEPLOYER"
commit_deploy_py_as "$WITHOUT_DEPLOYER" refs/heads/main
git_quiet -C "$CLONE" remote set-url origin "$WITHOUT_DEPLOYER"
run_subject "$CLONE" main
expect_failed "FAILED no deploy.py at the root of refs/remotes/origin/main in $CLONE" \
  "fetched origin/main without deploy.py"
expect_main_deployer "fetched origin/main without deploy.py"
expect_not_deployed "fetched origin/main without deploy.py"
[ "$(git -C "$CLONE" branch --show-current)" = "topic" ] || fail "fetched origin/main without deploy.py: switched"

# A folder inside a clone is not the clone: deploy.py at the root of main's tree is not in it, so it is refused, naming
# the folder git reads it as, before anything runs.
begin_case "folder inside the clone"
new_clone
run_subject "$CLONE/skills" main
expect_failed "FAILED $CLONE/skills is the folder skills/ inside a clone, not the clone's top folder" \
  "folder inside the clone"
expect_nothing_run "folder inside the clone"

# deploy.py is found in git's listing of the tree's root, given no path to match: git reads an inherited
# GIT_ICASE_PATHSPECS or GIT_GLOB_PATHSPECS as pathspec magic, which ls-tree refuses, so a path given would fail every
# update where either is exported. Each such update deploys.
for PATHSPEC_VARIABLE in GIT_ICASE_PATHSPECS GIT_GLOB_PATHSPECS; do
  begin_case "$PATHSPEC_VARIABLE exported"
  new_clone
  checkout_branch_deployer topic
  publish "change under $PATHSPEC_VARIABLE"
  export "$PATHSPEC_VARIABLE=1"
  run_subject "$CLONE" main
  unset "$PATHSPEC_VARIABLE"
  expect_status 0 "$PATHSPEC_VARIABLE exported"
  expect_main_deployer "$PATHSPEC_VARIABLE exported"
  expect_deployed "$PATHSPEC_VARIABLE exported"
done

# git that cannot say where the path is in its clone, or cannot list a tree deploy.py is read from, stops the update
# with git's reason, never as a top folder or a deploy.py missing: before anything runs for --show-prefix and main's
# tree, and for origin/main's tree after the fetch, after check and before the switch to main.
begin_case "git fails where deploy.py is read"
new_clone
checkout_branch_deployer topic
publish "change behind a failing ls-tree"
FETCHED_COMMIT=$(git -C "$SEED" rev-parse HEAD)
FAILING_GIT="$FIXTURE/failing git"
mkdir -p "$FAILING_GIT"
cat >"$FAILING_GIT/git" <<EOF
#!/usr/bin/env bash
case " \$* " in
  *" --show-prefix "*) [ -z "\${FAIL_PREFIX:-}" ] || { echo "fatal: prefix refused by the test" >&2; exit 128; } ;;
  *" ls-tree "*"\${FAIL_LS_TREE:-unset} "*) echo "fatal: ls-tree refused by the test" >&2; exit 128 ;;
esac
exec "$(command -v git)" "\$@"
EOF
chmod +x "$FAILING_GIT/git"
FAIL_PREFIX=1 PATH="$FAILING_GIT:$PATH" run_subject "$CLONE" main
expect_failed "FAILED cannot read where $CLONE is in its clone: fatal: prefix refused by the test" "prefix not read"
expect_nothing_run "prefix not read"
FAIL_LS_TREE=$(git -C "$CLONE" rev-parse "refs/heads/main^{tree}") PATH="$FAILING_GIT:$PATH" run_subject "$CLONE" main
expect_failed "FAILED cannot read deploy.py at the root of refs/heads/main in $CLONE: fatal: ls-tree refused by the test" \
  "main's tree not listed"
expect_nothing_run "main's tree not listed"
FAIL_LS_TREE=$FETCHED_COMMIT PATH="$FAILING_GIT:$PATH" run_subject "$CLONE" main
expect_failed "FAILED cannot read deploy.py at the root of refs/remotes/origin/main in $CLONE: fatal: ls-tree refused by the test" \
  "origin/main's tree not listed"
expect_main_deployer "origin/main's tree not listed"
expect_not_deployed "origin/main's tree not listed"
[ "$(git -C "$CLONE" branch --show-current)" = "topic" ] || fail "origin/main's tree not listed: switched"

# Main's tree that cannot be written out, here as git refuses the archive or mktemp the folder, stops before anything
# runs, and leaves no folder behind.
begin_case "main's tree not written out"
new_clone
checkout_branch_deployer topic
ARCHIVE_WRAPPER="$FIXTURE/archive wrapper"
mkdir -p "$ARCHIVE_WRAPPER" "$FIXTURE/tmp for the archive"
cat >"$ARCHIVE_WRAPPER/git" <<EOF
#!/usr/bin/env bash
case " \$* " in
  *" archive "*) echo "error: archive refused by the test" >&2; exit 1 ;;
esac
exec "$(command -v git)" "\$@"
EOF
chmod +x "$ARCHIVE_WRAPPER/git"
TMPDIR="$FIXTURE/tmp for the archive" PATH="$ARCHIVE_WRAPPER:$PATH" run_subject "$CLONE" main
expect_failed "FAILED cannot write main's tree out to read the pin with its deploy.py: error: archive refused by the test" \
  "main's tree not written out"
expect_nothing_run "main's tree not written out"
[ -z "$(ls -A "$FIXTURE/tmp for the archive")" ] ||
  fail "main's tree not written out: left behind: $(ls -A "$FIXTURE/tmp for the archive")"
FOLDER_WRAPPER="$FIXTURE/folder mktemp wrapper"
mkdir -p "$FOLDER_WRAPPER"
cat >"$FOLDER_WRAPPER/mktemp" <<EOF
#!/usr/bin/env bash
if [ "\${1:-}" = -d ]; then
  echo "mktemp: folder refused by the test" >&2
  exit 1
fi
exec "$(command -v mktemp)" "\$@"
EOF
chmod +x "$FOLDER_WRAPPER/mktemp"
TMPDIR="$FIXTURE/tmp for the archive" PATH="$FOLDER_WRAPPER:$PATH" run_subject "$CLONE" main
expect_failed "FAILED cannot create a temporary folder for main's tree: mktemp: folder refused by the test" \
  "main's folder not made"
expect_nothing_run "main's folder not made"
[ -z "$(ls -A "$FIXTURE/tmp for the archive")" ] ||
  fail "main's folder not made: left behind: $(ls -A "$FIXTURE/tmp for the archive")"

# A step that fails without a word is named with its exit status, never an empty reason: here git archive, and then
# tar, each exit without printing anything.
SILENT_STEPS="$FIXTURE/silent steps"
mkdir -p "$SILENT_STEPS"
cat >"$SILENT_STEPS/git" <<EOF
#!/usr/bin/env bash
case " \$* " in
  *" archive "*) [ -z "\${SILENT_ARCHIVE:-}" ] || exit 3 ;;
esac
exec "$(command -v git)" "\$@"
EOF
cat >"$SILENT_STEPS/tar" <<EOF
#!/usr/bin/env bash
[ -z "\${SILENT_TAR:-}" ] || exit 2
exec "$(command -v tar)" "\$@"
EOF
chmod +x "$SILENT_STEPS/git" "$SILENT_STEPS/tar"
SILENT_ARCHIVE=1 TMPDIR="$FIXTURE/tmp for the archive" PATH="$SILENT_STEPS:$PATH" run_subject "$CLONE" main
expect_failed "FAILED cannot write main's tree out to read the pin with its deploy.py: git archive exited 3 and printed nothing" \
  "silent archive"
expect_nothing_run "silent archive"
SILENT_TAR=1 TMPDIR="$FIXTURE/tmp for the archive" PATH="$SILENT_STEPS:$PATH" run_subject "$CLONE" main
expect_failed "FAILED cannot write main's tree out to read the pin with its deploy.py: tar exited 2 and printed nothing" \
  "silent tar"
expect_nothing_run "silent tar"
[ -z "$(ls -A "$FIXTURE/tmp for the archive")" ] ||
  fail "silent steps: left behind: $(ls -A "$FIXTURE/tmp for the archive")"

# A tar that stops reading before git archive has written everything, as macOS's stops at the archive's end marker
# with git's padding still to come, never fails the update: git archive writes a file, never into a pipe tar may close.
# The stand-in tar reads nothing from a pipe and exits; reading a file, it is tar itself.
begin_case "tar that stops reading early"
EARLY_TAR="$FIXTURE/early tar"
mkdir -p "$EARLY_TAR"
cat >"$EARLY_TAR/tar" <<EOF
#!/usr/bin/env bash
if [ -p /dev/stdin ]; then
  exec 0<&-
  exit 0
fi
exec "$(command -v tar)" "\$@"
EOF
chmod +x "$EARLY_TAR/tar"
PATH="$EARLY_TAR:$PATH" run_subject "$CLONE" main
expect_status 0 "tar that stops reading early"
expect_main_deployer "tar that stops reading early"
expect_deployed "tar that stops reading early"

# An update ended by a signal while main's deploy.py runs check removes main's tree and its own files through its EXIT
# trap. Main's check sends the update TERM. Windows ends a Git Bash process without running its traps, so the case runs
# where signals reach bash.
case "${OSTYPE:-}" in
  msys* | cygwin*) ;;
  *)
    begin_case "main's tree removed on a signal"
    new_clone
    checkout_branch_deployer topic
    mkdir -p "$FIXTURE/tmp for a signal"
    FAKE_CHECK_TERM=1 TMPDIR="$FIXTURE/tmp for a signal" run_subject "$CLONE" main
    expect_status 143 "main's tree removed on a signal"
    expect_main_deployer "main's tree removed on a signal"
    expect_not_deployed "main's tree removed on a signal"
    [ -z "$(ls -A "$FIXTURE/tmp for a signal")" ] ||
      fail "main's tree removed on a signal: left behind: $(ls -A "$FIXTURE/tmp for a signal")"
    [ "$(git -C "$CLONE" branch --show-current)" = "topic" ] || fail "main's tree removed on a signal: branch switched"
    ;;
esac

# Uncommitted tracked changes stop everything before the fetch.
begin_case 'dirty'
new_clone
BEFORE=$(git -C "$CLONE" rev-parse origin/main)
printf 'edit\n' >>"$CLONE/notes.txt"
publish "fourth change"
run_subject "$CLONE" main
expect_status 1 "dirty"
expect_first_line "DIRTY" "dirty"
expect_no_stderr "dirty"
grep -q "notes.txt" <<<"$OUTPUT" || fail "dirty: changed file not listed"
[ "$(git -C "$CLONE" rev-parse origin/main)" = "$BEFORE" ] || fail "dirty: fetched anyway"
expect_nothing_run "dirty"

# The check for uncommitted changes never writes the clone's index: a tracked file whose timestamp moved but whose
# content did not is one a status with optional locks refreshes in the index and writes back under its lock. The
# edit stops the run at its DIRTY line, before the checkout and fast-forward that write the index on purpose.
begin_case 'status leaves the index'
new_clone
touch -t 200001010000 "$CLONE/deploy.py"
printf 'edit\n' >>"$CLONE/notes.txt"
INDEX_BEFORE=$(cksum <"$CLONE/.git/index")
run_subject "$CLONE" main
expect_status 1 "status leaves the index"
expect_first_line "DIRTY" "status leaves the index"
[ "$(cksum <"$CLONE/.git/index")" = "$INDEX_BEFORE" ] || fail "status leaves the index: the index was rewritten"

# A main with its own commits is never merged, rebased, or reset.
begin_case 'diverged'
new_clone
git_quiet -C "$CLONE" commit --allow-empty -m "local work"
LOCAL=$(git -C "$CLONE" rev-parse HEAD)
publish "fifth change"
run_subject "$CLONE" main
expect_status 1 "diverged"
expect_first_line "NOT_FAST_FORWARD" "diverged"
expect_no_stderr "diverged"
[ "$(git -C "$CLONE" rev-parse HEAD)" = "$LOCAL" ] || fail "diverged: main moved"
grep -q "local work" <<<"$OUTPUT" || fail "diverged: local commit not listed: $OUTPUT"
expect_not_deployed "diverged"

# A diverged main stops before any checkout, so a clone on another branch stays on it.
begin_case 'diverged on topic'
new_clone
git_quiet -C "$CLONE" commit --allow-empty -m "local work"
LOCAL=$(git -C "$CLONE" rev-parse main)
git_quiet -C "$CLONE" checkout -b topic
publish "sixth change"
run_subject "$CLONE" main
expect_status 1 "diverged on topic"
expect_first_line "NOT_FAST_FORWARD" "diverged on topic"
expect_no_stderr "diverged on topic"
[ "$(git -C "$CLONE" branch --show-current)" = "topic" ] || fail "diverged on topic: branch switched"
[ "$(git -C "$CLONE" rev-parse main)" = "$LOCAL" ] || fail "diverged on topic: main moved"
expect_not_deployed "diverged on topic"

# A fast-forward Git refuses after the switch, here over an untracked file the update adds, switches back.
begin_case 'refused on topic'
new_clone
git_quiet -C "$CLONE" checkout -b topic
BEFORE=$(git -C "$CLONE" rev-parse main)
printf 'added\n' >"$SEED/added.txt"
git_quiet -C "$SEED" add added.txt
git_quiet -C "$SEED" commit -m "add a file"
git_quiet -C "$SEED" push origin main
printf 'untracked copy\n' >"$CLONE/added.txt"
run_subject "$CLONE" main
expect_status 1 "refused on topic"
expect_first_line "NOT_FAST_FORWARD" "refused on topic"
expect_no_stderr "refused on topic"
[ "$(git -C "$CLONE" branch --show-current)" = "topic" ] || fail "refused on topic: not switched back"
[ "$(git -C "$CLONE" rev-parse main)" = "$BEFORE" ] || fail "refused on topic: main moved"
[ "$(cat "$CLONE/added.txt")" = "untracked copy" ] || fail "refused on topic: untracked file overwritten"
expect_not_deployed "refused on topic"

# A detached HEAD is returned to the same commit.
begin_case 'refused detached'
git_quiet -C "$CLONE" checkout --detach topic
DETACHED=$(git -C "$CLONE" rev-parse HEAD)
run_subject "$CLONE" main
expect_status 1 "refused detached"
expect_first_line "NOT_FAST_FORWARD" "refused detached"
[ -z "$(git -C "$CLONE" branch --show-current)" ] || fail "refused detached: HEAD not detached"
[ "$(git -C "$CLONE" rev-parse HEAD)" = "$DETACHED" ] || fail "refused detached: not switched back"
expect_not_deployed "refused detached"

# When the switch back fails too, the output says the clone is still on main. A Git wrapper refuses that switch.
begin_case 'switch back refused'
git_quiet -C "$CLONE" checkout topic
WRAPPER="$FIXTURE/git wrapper"
mkdir -p "$WRAPPER"
cat >"$WRAPPER/git" <<EOF
#!/usr/bin/env bash
case " \$* " in
  *" switch --quiet --no-overwrite-ignore topic "*) echo "error: switch refused by the test" >&2; exit 1 ;;
esac
exec "$(command -v git)" "\$@"
EOF
chmod +x "$WRAPPER/git"
PATH="$WRAPPER:$PATH" run_subject "$CLONE" main
expect_status 1 "switch back refused"
expect_first_line "NOT_FAST_FORWARD" "switch back refused"
grep -qx "still on main: cannot switch back to topic: error: switch refused by the test" <<<"$OUTPUT" ||
  fail "switch back refused: no still-on-main line: $OUTPUT"
[ "$(git -C "$CLONE" branch --show-current)" = "main" ] || fail "switch back refused: expected main"
expect_not_deployed "switch back refused"

# A branch that cannot switch to main, here over an untracked file main tracks, is never forced.
begin_case 'checkout failed'
new_clone
git_quiet -C "$CLONE" checkout -b topic
git_quiet -C "$CLONE" rm --quiet notes.txt
git_quiet -C "$CLONE" commit -m "drop notes"
printf 'untracked copy\n' >"$CLONE/notes.txt"
run_subject "$CLONE" main
expect_status 1 "checkout failed"
expect_first_line "CHECKOUT_FAILED" "checkout failed"
expect_no_stderr "checkout failed"
[ "$(git -C "$CLONE" branch --show-current)" = "topic" ] || fail "checkout failed: branch switched"
[ "$(cat "$CLONE/notes.txt")" = "untracked copy" ] || fail "checkout failed: untracked file overwritten"
expect_not_deployed "checkout failed"

# An ignored file is the user's and no status names it, so neither the switch to main nor the fast-forward replaces one.
begin_case 'ignored file at the switch'
new_clone
git_quiet -C "$CLONE" checkout -b topic
git_quiet -C "$CLONE" rm --quiet --cached notes.txt
git_quiet -C "$CLONE" commit -m "stop tracking notes"
printf '/notes.txt\n' >>"$CLONE/.git/info/exclude"
printf 'ignored copy\n' >"$CLONE/notes.txt"
run_subject "$CLONE" main
expect_status 1 "ignored file at the switch"
expect_first_line "CHECKOUT_FAILED" "ignored file at the switch"
grep -q "notes.txt" <<<"$OUTPUT" || fail "ignored file at the switch: the file is not named: $OUTPUT"
[ "$(git -C "$CLONE" branch --show-current)" = "topic" ] || fail "ignored file at the switch: branch switched"
[ "$(cat "$CLONE/notes.txt")" = "ignored copy" ] || fail "ignored file at the switch: file overwritten"
expect_not_deployed "ignored file at the switch"

begin_case 'ignored file at the creation of main'
git_quiet -C "$CLONE" branch -D main
run_subject "$CLONE" main
expect_status 1 "ignored file at the creation of main"
expect_first_line "CHECKOUT_FAILED" "ignored file at the creation of main"
[ -z "$(git -C "$CLONE" branch --list main)" ] || fail "ignored file at the creation of main: main was created"
[ "$(cat "$CLONE/notes.txt")" = "ignored copy" ] || fail "ignored file at the creation of main: file overwritten"
expect_not_deployed "ignored file at the creation of main"

begin_case 'ignored file at the fast-forward'
new_clone
BEFORE=$(git -C "$CLONE" rev-parse main)
printf 'added\n' >"$SEED/ignored-here.txt"
git_quiet -C "$SEED" add ignored-here.txt
git_quiet -C "$SEED" commit -m "add a file a clone ignores"
git_quiet -C "$SEED" push origin main
printf '/ignored-here.txt\n' >>"$CLONE/.git/info/exclude"
printf 'ignored copy\n' >"$CLONE/ignored-here.txt"
run_subject "$CLONE" main
expect_status 1 "ignored file at the fast-forward"
expect_first_line "NOT_FAST_FORWARD" "ignored file at the fast-forward"
grep -q "ignored-here.txt" <<<"$OUTPUT" || fail "ignored file at the fast-forward: the file is not named: $OUTPUT"
[ "$(git -C "$CLONE" rev-parse main)" = "$BEFORE" ] || fail "ignored file at the fast-forward: main moved"
[ "$(cat "$CLONE/ignored-here.txt")" = "ignored copy" ] || fail "ignored file at the fast-forward: file overwritten"
expect_not_deployed "ignored file at the fast-forward"

# Nor does the switch back replace one a program writes while the clone is on main. The wrapper writes it as it refuses
# the fast-forward.
for BACK in branch detached; do
  begin_case "ignored file at the switch back, $BACK"
  new_clone
  git_quiet -C "$CLONE" checkout -b topic
  printf 'tracked\n' >"$CLONE/on-topic.txt"
  git_quiet -C "$CLONE" add on-topic.txt
  git_quiet -C "$CLONE" commit -m "track a file on topic"
  [ "$BACK" = branch ] || git_quiet -C "$CLONE" checkout --detach
  printf '/on-topic.txt\n' >>"$CLONE/.git/info/exclude"
  WRAPPER="$FIXTURE/git ignored back $BACK"
  mkdir -p "$WRAPPER"
  cat >"$WRAPPER/git" <<EOF
#!/usr/bin/env bash
case " \$* " in
  *" merge --ff-only "*) printf 'ignored copy\n' >"$CLONE/on-topic.txt"; echo "error: refused by the test" >&2; exit 1 ;;
esac
exec "$(command -v git)" "\$@"
EOF
  chmod +x "$WRAPPER/git"
  PATH="$WRAPPER:$PATH" run_subject "$CLONE" main
  expect_status 1 "ignored file at the switch back, $BACK"
  expect_first_line "NOT_FAST_FORWARD" "ignored file at the switch back, $BACK"
  grep -q "^still on main: .*on-topic.txt" <<<"$OUTPUT" ||
    fail "ignored file at the switch back, $BACK: the file is not named: $OUTPUT"
  [ "$(cat "$CLONE/on-topic.txt")" = "ignored copy" ] || fail "ignored file at the switch back, $BACK: file overwritten"
  expect_not_deployed "ignored file at the switch back, $BACK"
done

# An unreachable origin is reported without deploying.
begin_case 'fetch failed'
new_clone
git_quiet -C "$CLONE" remote set-url origin "$FIXTURE/missing.git"
run_subject "$CLONE" main
expect_status 1 "fetch failed"
expect_first_line "FETCH_FAILED" "fetch failed"
expect_no_stderr "fetch failed"
expect_not_deployed "fetch failed"

# An origin that wants a credential fails the update at once, as FETCH_FAILED, and starts none of the askpass helpers
# GIT_ASKPASS, SSH_ASKPASS, or core.askPass name, which would otherwise answer git or wait for a person. The origin is a
# local HTTP server that answers every request with 401 and a Basic challenge; it stops once its stop file appears.
begin_case 'origin wants a credential'
case "${OSTYPE:-}" in
  msys* | cygwin*) TEST_PYTHON=python ;;
  *) TEST_PYTHON=python3 ;;
esac
# The origin binds without HTTPServer's reverse lookup of its address, which can stall on a CI runner, and prints
# where it is stuck if it has not written its port file within 8 seconds, so the case's failure names the line.
cat >"$FIXTURE/asking_origin.py" <<'EOF'
import faulthandler, sys
faulthandler.dump_traceback_later(8, file=sys.stderr)
import http.server, os, socketserver, time
class Origin(http.server.HTTPServer):
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
class Unauthorized(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="test"')
        self.send_header("Content-Length", "0")
        self.end_headers()
    def log_message(self, *args):
        pass
server = Origin(("127.0.0.1", 0), Unauthorized)
server.timeout = 0.2
with open(sys.argv[1] + ".tmp", "w") as port:
    port.write(str(server.server_address[1]))
os.replace(sys.argv[1] + ".tmp", sys.argv[1])
faulthandler.cancel_dump_traceback_later()
ends = time.monotonic() + 300
while not os.path.exists(sys.argv[2]) and time.monotonic() < ends:
    server.handle_request()
EOF
"$TEST_PYTHON" "$FIXTURE/asking_origin.py" "$FIXTURE/origin port" "$FIXTURE/origin stop" 2>"$FIXTURE/origin stderr" &
SERVER_PID=$!
for _ in $(seq 1 100); do
  [ ! -s "$FIXTURE/origin port" ] || break
  sleep 0.1
done
if [ ! -s "$FIXTURE/origin port" ]; then
  # Say which Python ran, whether it was still starting or had ended, and what it wrote, so a CI leg's failure names
  # its cause.
  if kill -0 "$SERVER_PID" 2>/dev/null; then
    ORIGIN_STATE="was still starting after 10 seconds"
    kill "$SERVER_PID" 2>/dev/null || true
  else
    ORIGIN_STATUS=0
    wait "$SERVER_PID" || ORIGIN_STATUS=$?
    ORIGIN_STATE="exited with status $ORIGIN_STATUS"
  fi
  fail "origin wants a credential: the test origin did not start: $(command -v "$TEST_PYTHON") $ORIGIN_STATE;" \
    "its stderr: $(tr '\n' ' ' <"$FIXTURE/origin stderr")"
fi
cat >"$FIXTURE/askpass helper" <<EOF
#!/bin/sh
echo started >>"$FIXTURE/askpass ran"
echo answer
EOF
chmod +x "$FIXTURE/askpass helper"
new_clone
git_quiet -C "$CLONE" remote set-url origin "http://127.0.0.1:$(<"$FIXTURE/origin port")/repository.git"
git_quiet -C "$CLONE" config core.askPass "$FIXTURE/askpass helper"
GIT_ASKPASS="$FIXTURE/askpass helper" SSH_ASKPASS="$FIXTURE/askpass helper" SSH_ASKPASS_REQUIRE=force \
  NO_PROXY=127.0.0.1 no_proxy=127.0.0.1 run_subject "$CLONE" main
: >"$FIXTURE/origin stop"
wait "$SERVER_PID" || true
expect_status 1 "origin wants a credential"
expect_first_line "FETCH_FAILED" "origin wants a credential"
expect_no_stderr "origin wants a credential"
[ ! -e "$FIXTURE/askpass ran" ] || fail "origin wants a credential: an askpass helper ran"
expect_not_deployed "origin wants a credential"

# A fetch that origin answered but the clone could not take, here a stale lock on the ref it writes, is the clone's
# failure, named with git's reason, never FETCH_FAILED, which sends the user to sign in to origin.
begin_case 'ref lock in the clone'
new_clone
publish "change behind a stale lock"
mkdir -p "$CLONE/.git/refs/remotes/origin"
: >"$CLONE/.git/refs/remotes/origin/main.lock"
run_subject "$CLONE" main
expect_failed "FAILED remote_refs.py fetch failed: error: cannot lock ref 'refs/remotes/origin/main'" "ref lock"
expect_not_deployed "ref lock"

# A Git command that fails outright is a named failure.
begin_case 'status failed'
new_clone
printf 'not an index' >"$CLONE/.git/index"
run_subject "$CLONE" main
expect_failed "FAILED git status failed: " "status failed"
expect_not_deployed "status failed"

# Another program's text reaches the terminal only as ejryan89-skill-core's flat_output.py shows it: each control
# character, such as ESC, which starts a terminal escape, as a space, and each invisible one, such as U+202E, a
# right-to-left override, as its escape. A stand-in for git prints both where the step UNSAFE_STEP names fails: git
# status, whose error is the reason on a FAILED line, and the switch to main and the fast-forward, whose errors are the
# lines below CHECKOUT_FAILED and NOT_FAST_FORWARD. A pulled commit whose subject holds both is listed the same way.
begin_case 'terminal and format characters'
UNSAFE_SHIM="$FIXTURE/unsafe shim"
mkdir -p "$UNSAFE_SHIM"
cat >"$UNSAFE_SHIM/git" <<'EOF'
#!/usr/bin/env bash
case "$UNSAFE_STEP $* " in
  "status "*" status --porcelain "* | "switch "*" switch --quiet --no-overwrite-ignore main "* | "merge "*" merge --ff-only "*)
    printf 'error: \033[31mred\033[0m\n\342\200\256right to left\n' >&2
    exit 1
    ;;
  "back "*" merge --ff-only "* | "back "*" switch --quiet --no-overwrite-ignore topic"*)
    printf 'error: \033[31mred\033[0m\n\342\200\256right to left\n' >&2
    exit 1
    ;;
esac
exec "$REAL_GIT" "$@"
EOF
chmod +x "$UNSAFE_SHIM/git"
REAL_GIT=$(command -v git)
export REAL_GIT
unsafe_run() {
  UNSAFE_STEP=$1 PATH="$UNSAFE_SHIM:$PATH" run_subject "$CLONE" main
}
# No line holds ESC or U+202E as it came, and the output is exactly the lines given after the case's name.
expect_shown() {
  local name=$1 expected
  shift
  expected=$(printf '%s\n' "$@")
  expect_status 1 "$name"
  expect_no_stderr "$name"
  [ "$OUTPUT" = "$expected" ] || fail "$name: expected: $expected; got: $OUTPUT"
  expect_not_deployed "$name"
}
UNSAFE_LINE='error: [31mred [0m \u202eright to left'
new_clone
unsafe_run status
expect_shown "unsafe status" "FAILED git status failed: $UNSAFE_LINE"
git_quiet -C "$CLONE" checkout -b topic
unsafe_run switch
expect_shown "unsafe checkout" CHECKOUT_FAILED 'error:  [31mred [0m' '\u202eright to left'
git_quiet -C "$CLONE" checkout main
publish "behind an unsafe fast-forward"
unsafe_run merge
expect_shown "unsafe fast-forward" NOT_FAST_FORWARD 'error:  [31mred [0m' '\u202eright to left'
# The branch the clone was found on is git's text too: when the switch back to it fails, the still-on-main line names
# it as flat_output.py shows it. Here the step "back" fails the fast-forward and the switch back to a branch whose name
# ends in U+202E.
git_quiet -C "$CLONE" checkout -b $'topic\342\200\256'
unsafe_run back
expect_shown "unsafe branch" NOT_FAST_FORWARD 'error:  [31mred [0m' '\u202eright to left' \
  'still on main: cannot switch back to topic\u202e: error: [31mred [0m \u202eright to left'
git_quiet -C "$CLONE" checkout main
publish $'unsafe \033[2J subject \342\200\256'
run_subject "$CLONE" main
expect_status 0 "unsafe subject"
grep -qxF "$(head_of "$SEED" HEAD) unsafe  [2J subject \\u202e" <<<"$OUTPUT" ||
  fail "unsafe subject: the commit was not listed as flat_output.py shows it: $OUTPUT"
case "$OUTPUT" in
  *$'\033'* | *$'\342\200\256'*) fail "unsafe subject: ESC or U+202E reached the output: $OUTPUT" ;;
esac

# A script that cannot make its temporary copy stops before any Git command. TMPDIR names a folder no file can be made
# in, and a mktemp wrapper does what macOS's mktemp does: given no template, it makes the file in a folder of its own,
# the user's temporary folder there, ahead of TMPDIR. So the copy fails on every platform only while update.sh names its
# files from a template under TMPDIR. Where the platform has user ids, that is a folder of the user's own that the user
# cannot write, which private_folder.py accepts, since a folder that does not exist is refused before mktemp runs; on
# Windows, where a folder's mode bits do not stop a write, it is a folder that does not exist.
begin_case 'no temporary copy'
new_clone
NO_COPY_TMPDIR="$FIXTURE/absent temporary directory"
case "${OSTYPE:-}" in
  msys* | cygwin*) ;;
  *)
    NO_COPY_TMPDIR="$FIXTURE/read-only temporary directory"
    mkdir -p "$NO_COPY_TMPDIR"
    chmod 555 "$NO_COPY_TMPDIR"
    ;;
esac
DARWIN_MKTEMP="$FIXTURE/darwin mktemp wrapper"
mkdir -p "$DARWIN_MKTEMP" "$FIXTURE/darwin user temp"
cat >"$DARWIN_MKTEMP/mktemp" <<EOF
#!/usr/bin/env bash
[ \$# -ne 0 ] || set -- "$FIXTURE/darwin user temp/tmp.XXXXXXXXXX"
exec "$(command -v mktemp)" "\$@"
EOF
chmod +x "$DARWIN_MKTEMP/mktemp"
export FAKE_DEPLOY_LOG="$FIXTURE/deploy-$case_number.log"
: >"$FAKE_DEPLOY_LOG"
set +e
OUTPUT=$(TMPDIR="$NO_COPY_TMPDIR" PATH="$DARWIN_MKTEMP:$PATH" bash "$SUBJECT" "$CLONE" main 2>"$FIXTURE/stderr")
status=$?
set -e
expect_failed "FAILED cannot create a temporary copy of update.sh: " "no temporary copy"
expect_not_deployed "no temporary copy"
case "${OSTYPE:-}" in
  msys* | cygwin*) ;;
  *)
    chmod 755 "$NO_COPY_TMPDIR"
    # A TMPDIR that does not exist is one another account could make first, so it is refused before mktemp.
    begin_case 'temporary directory that does not exist'
    TMPDIR="$FIXTURE/absent temporary directory" run_subject "$CLONE" main
    expect_failed "FAILED cannot make update.sh's temporary files: the temporary directory $FIXTURE/absent temporary directory cannot be examined: " \
      "temporary directory that does not exist"
    expect_nothing_run "temporary directory that does not exist"
    ;;
esac

# A script that cannot make the file the deployer's errors are kept in stops before any Git command too, and removes
# its temporary copy. A mktemp wrapper makes the copy and refuses every later call.
begin_case 'no file for the errors'
MKTEMP_WRAPPER="$FIXTURE/mktemp wrapper"
mkdir -p "$MKTEMP_WRAPPER" "$FIXTURE/tmp for the errors"
cat >"$MKTEMP_WRAPPER/mktemp" <<EOF
#!/usr/bin/env bash
if [ -e "$MKTEMP_WRAPPER/made" ]; then
  echo "mktemp: refused by the test" >&2
  exit 1
fi
: >"$MKTEMP_WRAPPER/made"
exec "$(command -v mktemp)" "\$@"
EOF
chmod +x "$MKTEMP_WRAPPER/mktemp"
TMPDIR="$FIXTURE/tmp for the errors" PATH="$MKTEMP_WRAPPER:$PATH" run_subject "$CLONE" main
expect_failed "FAILED cannot create a temporary file for the deployer's errors: mktemp: refused by the test" \
  "no file for the errors"
expect_nothing_run "no file for the errors"
[ -z "$(ls -A "$FIXTURE/tmp for the errors")" ] ||
  fail "no file for the errors: temporary copy left behind: $(ls -A "$FIXTURE/tmp for the errors")"

# The same holds for the file that keeps git's errors, which update.sh makes after the deployer's: a mktemp wrapper
# makes the copy and the deployer's file and refuses the third call, and both files made are removed.
begin_case 'no file for git errors'
GIT_MKTEMP_WRAPPER="$FIXTURE/git mktemp wrapper"
mkdir -p "$GIT_MKTEMP_WRAPPER" "$FIXTURE/tmp for git errors"
cat >"$GIT_MKTEMP_WRAPPER/mktemp" <<EOF
#!/usr/bin/env bash
made=\$(cat "$GIT_MKTEMP_WRAPPER/made" 2>/dev/null || echo 0)
if [ "\$made" -ge 2 ]; then
  echo "mktemp: refused by the test" >&2
  exit 1
fi
echo \$((made + 1)) >"$GIT_MKTEMP_WRAPPER/made"
exec "$(command -v mktemp)" "\$@"
EOF
chmod +x "$GIT_MKTEMP_WRAPPER/mktemp"
TMPDIR="$FIXTURE/tmp for git errors" PATH="$GIT_MKTEMP_WRAPPER:$PATH" run_subject "$CLONE" main
expect_failed "FAILED cannot create a temporary file for git's errors: mktemp: refused by the test" \
  "no file for git errors"
expect_nothing_run "no file for git errors"
[ "$(cat "$GIT_MKTEMP_WRAPPER/made")" = "2" ] || fail "no file for git errors: the first two files were not made"
[ -z "$(ls -A "$FIXTURE/tmp for git errors")" ] ||
  fail "no file for git errors: temporary files left behind: $(ls -A "$FIXTURE/tmp for git errors")"

# Every temporary file, the copy, the deployer's errors, git's errors, and the folder main's tree is written to for a
# clone on another branch, is named from a template under TMPDIR: a mktemp wrapper refuses any call that names none
# there, as a bare mktemp on macOS would make its file elsewhere, so a full update from such a branch deploys only while
# each of the four names its template. Each is removed when the update ends. Where the platform has user ids, the
# template names TMPDIR resolved through its links, as private_folder.py judged it.
begin_case 'every file under TMPDIR'
new_clone
checkout_branch_deployer topic
UNDER_TMPDIR="$FIXTURE/tmp for every file"
TEMPLATE_MKTEMP="$FIXTURE/template mktemp wrapper"
mkdir -p "$TEMPLATE_MKTEMP" "$UNDER_TMPDIR"
UNDER_TMPDIR_RESOLVED=$(cd -- "$UNDER_TMPDIR" && pwd -P)
cat >"$TEMPLATE_MKTEMP/mktemp" <<EOF
#!/usr/bin/env bash
NAMED=\${1:-}
[ "\$NAMED" != -d ] || NAMED=\${2:-}
case "\$NAMED" in
  "$UNDER_TMPDIR/"* | "$UNDER_TMPDIR_RESOLVED/"*) exec "$(command -v mktemp)" "\$@" ;;
esac
echo "mktemp: no template under TMPDIR: \$*" >&2
exit 1
EOF
chmod +x "$TEMPLATE_MKTEMP/mktemp"
TMPDIR="$UNDER_TMPDIR" PATH="$TEMPLATE_MKTEMP:$PATH" run_subject "$CLONE" main
expect_status 0 "every file under TMPDIR"
expect_deployed "every file under TMPDIR"
expect_main_deployer "every file under TMPDIR"
[ -z "$(ls -A "$UNDER_TMPDIR")" ] ||
  fail "every file under TMPDIR: temporary files left behind: $(ls -A "$UNDER_TMPDIR")"

# A failing deploy is reported with its exit code.
begin_case 'deploy failed'
new_clone
export FAKE_DEPLOY_EXIT=7
run_subject "$CLONE" main
unset FAKE_DEPLOY_EXIT
expect_status 1 "deploy failed"
expect_first_line "UP_TO_DATE $(head_of "$CLONE" HEAD)" "deploy failed"
[ "$(printf '%s\n' "$OUTPUT" | tail -n 1)" = "DEPLOY_FAILED 7" ] || fail "deploy failed: missing DEPLOY_FAILED 7: $OUTPUT"
expect_deployed "deploy failed"

# With no release tag on either side there is no release to cross, so the update proceeds.
begin_case 'no tag'
new_clone
publish "untagged change"
run_subject "$CLONE" main
expect_status 0 "no tag"
grep -q "^UPDATED " <<<"$OUTPUT" || fail "no tag: expected UPDATED: $OUTPUT"
if grep -q "CROSSED" <<<"$OUTPUT"; then fail "no tag: crossing reported"; fi
expect_no_stderr "no tag"
expect_deployed "no tag"

# A release tag on local main only cannot be crossed, so the gate passes and the diverged main stops the update.
begin_case 'local tag only'
new_clone
git_quiet -C "$CLONE" commit --allow-empty -m "local release"
git_quiet -C "$CLONE" tag v0.9.0
publish "upstream after local release"
run_subject "$CLONE" main
expect_status 1 "local tag only"
expect_first_line "NOT_FAST_FORWARD" "local tag only"
expect_not_deployed "local tag only"

# The branch the clone was found on is recorded by its full name and switched back to as a branch, so a tag of the
# same name, which git's short form of the branch would have to step around as heads/<branch>, never leaves HEAD
# detached at the branch's commit after a fast-forward git refuses.
begin_case 'refused on a branch a tag shares its name with'
new_clone
git_quiet -C "$CLONE" checkout -b topic
git_quiet -C "$CLONE" tag topic
printf 'added\n' >"$SEED/added again.txt"
git_quiet -C "$SEED" add "added again.txt"
git_quiet -C "$SEED" commit -m "add another file"
git_quiet -C "$SEED" push origin main
printf 'untracked copy\n' >"$CLONE/added again.txt"
run_subject "$CLONE" main
expect_status 1 "refused on a shared name"
expect_first_line "NOT_FAST_FORWARD" "refused on a shared name"
expect_no_stderr "refused on a shared name"
if grep -q "^still on main:" <<<"$OUTPUT"; then fail "refused on a shared name: not switched back: $OUTPUT"; fi
[ "$(git -C "$CLONE" symbolic-ref --quiet HEAD)" = "refs/heads/topic" ] ||
  fail "refused on a shared name: HEAD is not the branch topic: $(git -C "$CLONE" rev-parse --symbolic-full-name HEAD)"
expect_not_deployed "refused on a shared name"

# With no local main, main is created on the branch at origin/main, tracking it, and switched to as a branch: a ref
# named refs/remotes/main/HEAD, through which checkout would resolve main to another commit and leave HEAD detached
# there, is never taken for it.
begin_case 'no local main beside refs/remotes/main/HEAD'
new_clone
git_quiet -C "$CLONE" checkout -q --detach
git_quiet -C "$CLONE" branch -q -D main
SIDE=$(git -C "$CLONE" commit-tree -p HEAD -m "not on main" "HEAD^{tree}")
git_quiet -C "$CLONE" update-ref refs/remotes/main/HEAD "$SIDE"
publish "change past a lookalike remote HEAD"
run_subject "$CLONE" main
expect_status 0 "remote main HEAD"
expect_first_line "UP_TO_DATE $(head_of "$SEED" HEAD)" "remote main HEAD"
[ "$(git -C "$CLONE" symbolic-ref --quiet HEAD)" = "refs/heads/main" ] ||
  fail "remote main HEAD: HEAD is not the branch main: $(git -C "$CLONE" rev-parse --symbolic-full-name HEAD)"
[ "$(git -C "$CLONE" rev-parse HEAD)" = "$(git -C "$SEED" rev-parse HEAD)" ] || fail "remote main HEAD: main not at origin/main"
[ "$(git -C "$CLONE" rev-parse --symbolic-full-name 'main@{upstream}')" = "refs/remotes/origin/main" ] ||
  fail "remote main HEAD: main does not track origin/main"
expect_deployed "remote main HEAD"

echo "update.sh main channel tests passed"
