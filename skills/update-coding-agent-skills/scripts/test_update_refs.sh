#!/usr/bin/env bash
set -Eeuo pipefail

# The clone's refs and git's environment: a clone pulled by hand or with no local main, release tags the update
# cannot compare, repository-selecting variables, tags named like a branch, and readings git cannot give.
# test_update_fixture.sh makes the fixture and the helpers every update.sh suite shares.
# shellcheck source=skills/update-coding-agent-skills/scripts/test_update_fixture.sh
source "$(dirname "$0")/test_update_fixture.sh"

# The cases start from the releases the release gate's cases publish, through v3.0.0.
publish_through v3.0.0
# The git wrapper the cases below write, made runnable once so each write keeps it so.
WRAPPER="$FIXTURE/git wrapper"
mkdir -p "$WRAPPER"
: >"$WRAPPER/git"
chmod +x "$WRAPPER/git"

# A clone pulled by hand past a release that raises the major, and not redeployed, stops at the deployed commit's
# release, not at local main's, and lists the commits the update would deploy.
begin_case 'pulled by hand'
new_clone
publish "fourth major"
tag_upstream v4.0.0
git_quiet -C "$CLONE" pull --ff-only
run_subject "$CLONE" main
expect_status 1 "pulled by hand"
expect_first_line "MAJOR_UPDATE v3.0.0..v4.0.0" "pulled by hand"
expect_no_stderr "pulled by hand"
grep -q "fourth major" <<<"$OUTPUT" || fail "pulled by hand: pending commit not listed: $OUTPUT"
expect_not_deployed "pulled by hand"
run_subject "$CLONE" main --cross-major
expect_status 0 "pulled by hand accepted"
expect_first_line "UP_TO_DATE $(head_of "$CLONE" HEAD)" "pulled by hand accepted"
grep -qx "CROSSED v3.0.0..v4.0.0" <<<"$OUTPUT" || fail "pulled by hand accepted: crossing not named: $OUTPUT"
expect_deployed "pulled by hand accepted"

# A clone with no local main, detached at the release origin/main is on, is at that release and updates.
begin_case 'no local main'
new_clone --branch v4.0.0
! git -C "$CLONE" show-ref --verify --quiet refs/heads/main || fail "no local main: the clone has a main"
run_subject "$CLONE" main
expect_status 0 "no local main"
expect_first_line "UP_TO_DATE $(head_of "$SEED" HEAD)" "no local main"
expect_no_stderr "no local main"
expect_deployed "no local main"

# A clone with no local main, whose deployed commit check does not name, has no commit to start a list from: the stop
# on either channel, and the release channel's update once --cross-major accepts it, each say so in an UNLISTED line
# in place of the commits, never an empty list that reads as nothing to deploy.
begin_case 'no local main and no deployed commit'
for CHANNEL in release main; do
  new_clone --branch v3.0.0
  rm -- "$CLONE/.fake-deployed"
  run_subject "$CLONE" "$CHANNEL"
  expect_status 1 "no base $CHANNEL"
  expect_first_line "MAJOR_UPDATE unknown..v4.0.0" "no base $CHANNEL"
  expect_no_stderr "no base $CHANNEL"
  END=refs/remotes/origin/main
  [ "$CHANNEL" = main ] || END=refs/tags/v4.0.0
  [ "$(printf '%s\n' "$OUTPUT" | wc -l | tr -d ' ')" = "2" ] || fail "no base $CHANNEL: expected two lines: $OUTPUT"
  case "${OUTPUT#*$'\n'}" in
    "UNLISTED refs/heads/main..$END "?*) ;;
    *) fail "no base $CHANNEL: the commits were neither listed nor named unlisted: $OUTPUT" ;;
  esac
  expect_not_deployed "no base $CHANNEL"
done
run_subject "$CLONE" release --cross-major
expect_status 0 "no base accepted"
expect_first_line "UPDATED unknown..v4.0.0" "no base accepted"
LISTED=$(printf '%s\n' "$OUTPUT" | sed -n 2p)
case "$LISTED" in
  "UNLISTED refs/heads/main..refs/tags/v4.0.0 "?*) ;;
  *) fail "no base accepted: the commits were neither listed nor named unlisted: $OUTPUT" ;;
esac
grep -qx "CROSSED unknown..v4.0.0" <<<"$OUTPUT" || fail "no base accepted: crossing not named: $OUTPUT"
expect_deployed "no base accepted" "--all --at refs/tags/v4.0.0"

# Main is looked up by its full name exactly, so a tag whose own name is refs/heads/main, which git's lookup rules would
# find for refs/heads/main while the clone has no local main, is never read as main: the commits are still named
# unlisted, on the stop and once --cross-major accepts it, never listed from the tag.
begin_case 'no local main, a tag named refs/heads/main'
for CHANNEL in release main; do
  new_clone --branch v3.0.0
  rm -- "$CLONE/.fake-deployed"
  git_quiet -C "$CLONE" tag refs/heads/main
  run_subject "$CLONE" "$CHANNEL"
  expect_status 1 "lookalike tag $CHANNEL"
  expect_first_line "MAJOR_UPDATE unknown..v4.0.0" "lookalike tag $CHANNEL"
  END=refs/remotes/origin/main
  [ "$CHANNEL" = main ] || END=refs/tags/v4.0.0
  [ "$(printf '%s\n' "$OUTPUT" | wc -l | tr -d ' ')" = "2" ] || fail "lookalike tag $CHANNEL: expected two lines: $OUTPUT"
  case "${OUTPUT#*$'\n'}" in
    "UNLISTED refs/heads/main..$END not listed: "?*) ;;
    *) fail "lookalike tag $CHANNEL: the commits were not named unlisted: $OUTPUT" ;;
  esac
done
run_subject "$CLONE" release --cross-major
expect_status 0 "lookalike tag accepted"
expect_first_line "UPDATED unknown..v4.0.0" "lookalike tag accepted"
case "$(printf '%s\n' "$OUTPUT" | sed -n 2p)" in
  "UNLISTED refs/heads/main..refs/tags/v4.0.0 not listed: "?*) ;;
  *) fail "lookalike tag accepted: the commits were not named unlisted: $OUTPUT" ;;
esac
expect_deployed "lookalike tag accepted" "--all --at refs/tags/v4.0.0"

# A release whose major or minor is longer than Bash's integers hold is compared exactly, as release_tags.py reads it,
# so a raised major stops the update as any other does; the tag is then removed so the cases below follow the releases
# above.
begin_case 'oversized tag'
new_clone
publish "oversized release"
for TAG in v99999999999999999999.0.0 v5.99999999999999999999.0; do
  tag_upstream "$TAG"
  run_subject "$CLONE" main
  expect_status 1 "oversized tag $TAG"
  expect_first_line "MAJOR_UPDATE v4.0.0..$TAG" "oversized tag $TAG"
  expect_no_stderr "oversized tag $TAG"
  expect_not_deployed "oversized tag $TAG"
  git_quiet -C "$SEED" push origin ":refs/tags/$TAG"
  git_quiet -C "$SEED" tag -d "$TAG"
  git_quiet -C "$CLONE" tag -d "$TAG"
done

# A component's leading zeros do not count toward its length: a deployed commit whose only release is a zero-padded
# 3.0.0 is compared as 3.0.0.
begin_case 'leading zeros'
PADDED=v00000000000000000000003.0.0
PADDED_COMMIT=$(git -C "$CLONE" commit-tree -m "padded release" "HEAD^{tree}")
git_quiet -C "$CLONE" tag "$PADDED" "$PADDED_COMMIT"
FAKE_CHECK_OUTPUT="Deployed commit: $PADDED_COMMIT" run_subject "$CLONE" main
expect_status 1 "leading zeros"
expect_first_line "MAJOR_UPDATE $PADDED..v4.0.0" "leading zeros"
expect_no_stderr "leading zeros"
expect_not_deployed "leading zeros"
git_quiet -C "$CLONE" tag -d "$PADDED"

# A repository-selecting variable a shell or a git hook exported does not point the update at another clone.
begin_case 'repository variables'
new_clone
OTHER=$CLONE
OTHER_HEAD=$(head_of "$OTHER" HEAD)
new_clone
publish "change while GIT_DIR names another clone"
export GIT_DIR="$OTHER/.git" GIT_INDEX_FILE="$OTHER/.git/index" GIT_NAMESPACE="elsewhere"
run_subject "$CLONE" main
unset GIT_DIR GIT_INDEX_FILE GIT_NAMESPACE
expect_status 0 "repository variables"
[ "$(head_of "$CLONE" HEAD)" = "$(head_of "$SEED" HEAD)" ] || fail "repository variables: the named clone did not move"
[ "$(head_of "$OTHER" HEAD)" = "$OTHER_HEAD" ] || fail "repository variables: the other clone moved"
expect_deployed "repository variables"

# Windows reads an environment name in any case, so git there takes git_dir as GIT_DIR; the update unsets each spelling.
begin_case 'repository variables in any case'
new_clone
OTHER=$CLONE
OTHER_HEAD=$(head_of "$OTHER" HEAD)
new_clone
publish "change while git_dir names another clone"
export git_dir="$OTHER/.git" Git_Index_File="$OTHER/.git/index" Git_Namespace="elsewhere"
run_subject "$CLONE" main
unset git_dir Git_Index_File Git_Namespace
expect_status 0 "repository variables in any case"
[ "$(head_of "$CLONE" HEAD)" = "$(head_of "$SEED" HEAD)" ] || fail "repository variables in any case: the named clone did not move"
[ "$(head_of "$OTHER" HEAD)" = "$OTHER_HEAD" ] || fail "repository variables in any case: the other clone moved"
expect_deployed "repository variables in any case"

# A tag named like a branch the update reads, in any case, stops it before the fetch, whether origin publishes it or the
# clone holds it, and never moves main. The tagged commit is not on origin's main, so a tag that stood in for the branch
# would fast-forward main to it; on a disk that compares names without case, git finds refs/tags/MAIN for main.
begin_case 'tag shadows a branch'
SIDE=$(git -C "$SEED" commit-tree -p HEAD -m "not on main" "HEAD^{tree}")
expect_shadowed() {
  expect_status 1 "$2"
  [ "$OUTPUT" = "TAG_SHADOWS_BRANCH"$'\n'"$1" ] || fail "$2: expected TAG_SHADOWS_BRANCH and '$1', got: $OUTPUT"
  expect_no_stderr "$2"
  [ "$(git -C "$CLONE" rev-parse refs/heads/main)" = "$BEFORE" ] || fail "$2: main moved"
  [ "$(git -C "$CLONE" rev-parse refs/remotes/origin/main)" = "$FETCHED" ] || fail "$2: fetched anyway"
  expect_not_deployed "$2"
}
for NAME in origin/main main MAIN Origin/Main; do
  new_clone
  BEFORE=$(git -C "$CLONE" rev-parse refs/heads/main)
  FETCHED=$(git -C "$CLONE" rev-parse refs/remotes/origin/main)
  publish "change while origin has a tag $NAME"
  git_quiet -C "$SEED" push origin "$SIDE:refs/tags/$NAME"
  run_subject "$CLONE" main
  expect_shadowed "refs/tags/$NAME on origin" "remote tag $NAME"
  ! git -C "$CLONE" show-ref --verify --quiet "refs/tags/$NAME" || fail "remote tag $NAME: the tag was fetched"
  git_quiet -C "$SEED" push origin ":refs/tags/$NAME"
done
for NAME in origin/main main MAIN Origin/Main; do
  new_clone
  BEFORE=$(git -C "$CLONE" rev-parse refs/heads/main)
  FETCHED=$(git -C "$CLONE" rev-parse refs/remotes/origin/main)
  git_quiet -C "$CLONE" tag "$NAME" "$SIDE"
  publish "change while the clone has a tag $NAME"
  run_subject "$CLONE" main
  expect_shadowed "refs/tags/$NAME in the clone" "local tag $NAME"
done
# Shadows on origin and in the clone at once are listed together, origin's first, one to a line.
new_clone
BEFORE=$(git -C "$CLONE" rev-parse refs/heads/main)
FETCHED=$(git -C "$CLONE" rev-parse refs/remotes/origin/main)
git_quiet -C "$CLONE" tag origin/main "$SIDE"
publish "change while origin and the clone both have a shadowing tag"
git_quiet -C "$SEED" push origin "$SIDE:refs/tags/main"
run_subject "$CLONE" main
git_quiet -C "$SEED" push origin ":refs/tags/main"
expect_shadowed "refs/tags/main on origin"$'\n'"refs/tags/origin/main in the clone" "remote and local tags"

# A shadowing tag origin publishes after the check is not fetched by its exact name, and is named when the fetch
# brought it in another case: remote_refs.py runs both calls to origin through ejryan89-skill-core's GitClient, which a
# Git wrapper here cannot stand in for, so test_remote_refs.py fetches from an origin holding such tags, and
# test_update_installed.sh holds the stop on a fetch that names one.

# A reading Git cannot give is a named failure, never an empty answer: the list of repository-selecting variables, which
# would otherwise leave every one in place. The clone's tags are read by remote_refs.py, whose suite holds that case.
begin_case 'readings git cannot give'
new_clone
FETCHED=$(git -C "$CLONE" rev-parse origin/main)
publish "change while git cannot list the repository-selecting variables"
cat >"$WRAPPER/git" <<EOF
#!/usr/bin/env bash
case " \$* " in
  *" rev-parse --local-env-vars "*) echo "fatal: refused by the test" >&2; exit 128 ;;
esac
exec "$(command -v git)" "\$@"
EOF
PATH="$WRAPPER:$PATH" run_subject "$CLONE" main
expect_failed "FAILED cannot list git's repository-selecting variables: fatal: refused by the test" \
  "git cannot list the variables"
[ "$(git -C "$CLONE" rev-parse origin/main)" = "$FETCHED" ] || fail "git cannot list the variables: fetched"
expect_not_deployed "git cannot list the variables"

# The commits an update lists after its first line, up to the deployer's output or the CROSSED line, are the given
# lines exactly.
expect_listed() {
  local listed
  listed=$(awk 'NR > 1 && ($0 == "fake deploy ran" || /^CROSSED /) { exit } NR > 1' <<<"$OUTPUT")
  [ "$listed" = "$1" ] || fail "$2: expected the commits:"$'\n'"$1"$'\n'"got: $OUTPUT"
}

# The pulled commits are listed from main's full object ids, never its short ones, which git would resolve as a ref
# first: a tag named like main's short id before the fast-forward, and a branch named like its short id after it, each
# at the first commit, would otherwise list every commit since then, or none.
begin_case 'refs named like short ids'
new_clone
BEFORE=$(git -C "$CLONE" rev-parse refs/heads/main)
publish "first change past a lookalike"
publish "second change past a lookalike"
AFTER=$(git -C "$SEED" rev-parse HEAD)
ROOT=$(git -C "$CLONE" rev-list --max-parents=0 HEAD)
git_quiet -C "$CLONE" tag "$(git -C "$CLONE" rev-parse --short "$BEFORE")" "$ROOT"
git_quiet -C "$CLONE" branch "$(git -C "$SEED" rev-parse --short "$AFTER")" "$ROOT"
run_subject "$CLONE" main
expect_status 0 "refs named like short ids"
expect_first_line "UPDATED $(head_of "$CLONE" "$BEFORE")..$(head_of "$CLONE" "$AFTER")" "refs named like short ids"
expect_no_stderr "refs named like short ids"
expect_listed "$(git -C "$CLONE" log --oneline --no-decorate "$BEFORE..$AFTER")" "refs named like short ids"
expect_deployed "refs named like short ids"

# The release channel lists the commits the release adds to local main as it was, when check names no deployed commit,
# from main's full object id too.
begin_case 'release ref named like a short id'
new_clone
git_quiet -C "$CLONE" reset --quiet --hard v3.0.0
BEFORE=$(git -C "$CLONE" rev-parse refs/heads/main)
git_quiet -C "$CLONE" tag "$(git -C "$CLONE" rev-parse --short "$BEFORE")" "$ROOT"
FAKE_CHECK_OUTPUT="Deployed commit: unknown" run_subject "$CLONE" release --cross-major
expect_status 0 "release ref named like a short id"
expect_first_line "UPDATED unknown..v4.0.0" "release ref named like a short id"
expect_no_stderr "release ref named like a short id"
expect_listed "$(git -C "$CLONE" log --oneline --no-decorate "$BEFORE..v4.0.0")" "release ref named like a short id"
expect_deployed "release ref named like a short id" "--all --at refs/tags/v4.0.0"

# What git writes to stderr while it succeeds is never read as its answer: a trace an inherited GIT_TRACE asks for, in
# any case, and a trace2 target the global configuration names, which the update leaves out of git's environment so
# git's quiet no stays one, as on a detached HEAD, and a warning, which a stand-in for git writes before every call.
# A clean clone so traced is not dirty, and the commits listed and the release compared are git's answers alone.
begin_case 'a trace or a warning on stderr'
for TRACE in GIT_TRACE GIT_TRACE2 Git_Trace global-trace2; do
  new_clone
  git_quiet -C "$CLONE" checkout -q --detach
  BEFORE=$(git -C "$CLONE" rev-parse refs/heads/main)
  publish "change under a trace: $TRACE"
  AFTER=$(git -C "$SEED" rev-parse HEAD)
  if [ "$TRACE" = global-trace2 ]; then
    TRACE_CONFIG="$FIXTURE/trace2.gitconfig"
    { cat -- "$GIT_CONFIG_GLOBAL" && printf '[trace2]\n  normalTarget = true\n'; } >"$TRACE_CONFIG"
    # The validation runner starts a suite with trace2's targets set to 0, which would outrank the configured one.
    unset GIT_TRACE2 GIT_TRACE2_PERF GIT_TRACE2_EVENT
    GIT_CONFIG_GLOBAL=$TRACE_CONFIG run_subject "$CLONE" main
  else
    export "$TRACE=1"
    run_subject "$CLONE" main
    unset "$TRACE"
  fi
  expect_status 0 "traced by $TRACE"
  expect_first_line "UPDATED $(head_of "$CLONE" "$BEFORE")..$(head_of "$CLONE" "$AFTER")" "traced by $TRACE"
  expect_listed "$(git -C "$CLONE" log --oneline --no-decorate "$BEFORE..$AFTER")" "traced by $TRACE"
  expect_deployed "traced by $TRACE"
done
WARNING_SHIM="$FIXTURE/warning shim"
mkdir -p "$WARNING_SHIM"
cat >"$WARNING_SHIM/git" <<EOF
#!/usr/bin/env bash
echo "warning: written by the test" >&2
exec "$(command -v git)" "\$@"
EOF
chmod +x "$WARNING_SHIM/git"
new_clone
BEFORE=$(git -C "$CLONE" rev-parse refs/heads/main)
publish "change under a warning"
AFTER=$(git -C "$SEED" rev-parse HEAD)
PATH="$WARNING_SHIM:$PATH" run_subject "$CLONE" main
expect_status 0 "warned main"
expect_first_line "UPDATED $(head_of "$CLONE" "$BEFORE")..$(head_of "$CLONE" "$AFTER")" "warned main"
expect_listed "$(git -C "$CLONE" log --oneline --no-decorate "$BEFORE..$AFTER")" "warned main"
expect_deployed "warned main"
FAKE_CHECK_OUTPUT="Deployed commit: $(git -C "$CLONE" rev-parse "v4.0.0^{commit}")" PATH="$WARNING_SHIM:$PATH" \
  run_subject "$CLONE" release
expect_status 0 "warned release"
expect_first_line "UP_TO_DATE v4.0.0" "warned release"
expect_deployed "warned release" "--all --at refs/tags/v4.0.0"

# Git for Windows moves a stream wherever GIT_REDIRECT_STDOUT or GIT_REDIRECT_STDERR says, and the update unsets both
# before its first git call: a stdout moved to a file would empty the list of repository-selecting variables, so a
# GIT_DIR naming another clone would steer every later call, and a stderr joined to stdout would read the warning a
# deprecated setting prints as a changed file. Other platforms' git reads neither variable.
begin_case 'streams git for Windows redirects'
case "${OSTYPE:-}" in
  msys* | cygwin*)
    new_clone
    OTHER=$CLONE
    OTHER_HEAD=$(git -C "$OTHER" rev-parse HEAD)
    new_clone
    BEFORE=$(git -C "$CLONE" rev-parse refs/heads/main)
    publish "change while stdout is redirected"
    AFTER=$(git -C "$SEED" rev-parse HEAD)
    : >"$FIXTURE/redirected stdout"
    export GIT_REDIRECT_STDOUT
    GIT_REDIRECT_STDOUT=$(cygpath -w "$FIXTURE/redirected stdout")
    export GIT_DIR="$OTHER/.git" GIT_INDEX_FILE="$OTHER/.git/index"
    run_subject "$CLONE" main
    unset GIT_REDIRECT_STDOUT GIT_DIR GIT_INDEX_FILE
    expect_status 0 "redirected stdout"
    expect_first_line "UPDATED $(head_of "$CLONE" "$BEFORE")..$(head_of "$CLONE" "$AFTER")" "redirected stdout"
    [ "$(git -C "$OTHER" rev-parse HEAD)" = "$OTHER_HEAD" ] || fail "redirected stdout: the other clone moved"
    expect_deployed "redirected stdout"
    new_clone
    git_quiet -C "$CLONE" config core.fsyncObjectFiles true
    BEFORE=$(git -C "$CLONE" rev-parse refs/heads/main)
    publish "change while stderr is joined to stdout"
    AFTER=$(git -C "$SEED" rev-parse HEAD)
    export GIT_REDIRECT_STDERR='2>&1'
    run_subject "$CLONE" main
    unset GIT_REDIRECT_STDERR
    expect_status 0 "stderr joined to stdout"
    expect_first_line "UPDATED $(head_of "$CLONE" "$BEFORE")..$(head_of "$CLONE" "$AFTER")" "stderr joined to stdout"
    expect_deployed "stderr joined to stdout"
    ;;
esac

# A git that fails without a word is named by its exit status, never an empty answer: a list of commits git log cannot
# give is an UNLISTED line naming git log's status, and a short name rev-parse cannot give a FAILED line naming its. A
# stand-in for git answers each form in FAKE_GIT_SILENT, <form>=><status>, with that status and nothing on either
# stream.
begin_case 'git silent where the update reads it'
cat >"$WRAPPER/git" <<EOF
#!/usr/bin/env bash
IFS='|' read -r -a entries <<<"\${FAKE_GIT_SILENT:-}"
for entry in "\${entries[@]}"; do
  if [[ " \$* " == *" \${entry%%=>*} "* ]]; then
    exit "\${entry#*=>}"
  fi
done
exec "$(command -v git)" "\$@"
EOF
new_clone
BEFORE=$(git -C "$CLONE" rev-parse refs/heads/main)
publish "change git log cannot list"
AFTER=$(git -C "$SEED" rev-parse HEAD)
PATH="$WRAPPER:$PATH" FAKE_GIT_SILENT="log --oneline --no-decorate=>3" run_subject "$CLONE" main
expect_status 0 "git log silent"
expect_first_line "UPDATED $(head_of "$CLONE" "$BEFORE")..$(head_of "$CLONE" "$AFTER")" "git log silent"
expect_listed "UNLISTED $BEFORE..$AFTER git log exited 3 and printed nothing" "git log silent"
expect_deployed "git log silent"
new_clone
publish "change whose short name git cannot give"
PATH="$WRAPPER:$PATH" FAKE_GIT_SILENT="rev-parse --short=>3" run_subject "$CLONE" main
expect_failed "FAILED cannot read the short name of main after the fast-forward: git rev-parse exited 3 and printed nothing" \
  "git rev-parse --short silent"
expect_not_deployed "git rev-parse --short silent"

# A shallow clone's cut history hides releases and commits, so on either channel the update stops in it before it reads a
# pin, calls origin, or runs deploy.py, and git fetch --unshallow alone is what the next run needs: a clone of depth 1
# follows one branch and holds no tag, and that fetch brings main's history and its release tags.
begin_case 'shallow clone'
URL="file://$UPSTREAM"
case "${OSTYPE:-}" in
  # Git for Windows opens a file URL of a drive-letter path.
  msys* | cygwin*) URL="file:///$(cygpath -m "$UPSTREAM")" ;;
esac
RELEASE=$(git -C "$SEED" tag --list 'v*' --merged HEAD --sort=-version:refname)
RELEASE=${RELEASE%%$'\n'*}
publish "after the last release, before the shallow clones"
for CHANNEL in release main; do
  CLONE="$FIXTURE/shallow $CHANNEL clone"
  git_quiet clone --depth 1 "$URL" "$CLONE"
  [ -z "$(git -C "$CLONE" tag)" ] || fail "shallow $CHANNEL: the clone holds a tag"
  BEFORE=$(git -C "$CLONE" rev-parse HEAD)
  printf '%s\n%s\n' "$BEFORE" v4.0.0 >"$CLONE/.fake-deployed"
  publish "change past the shallow $CHANNEL clone"
  run_subject "$CLONE" "$CHANNEL"
  expect_failed "FAILED $CLONE is a shallow clone, whose cut history cannot show which releases and commits main holds;\
 run 'git fetch --unshallow' in the clone, then retry" "shallow $CHANNEL"
  expect_nothing_run "shallow $CHANNEL"
  [ "$(git -C "$CLONE" rev-parse HEAD origin/main)" = "$BEFORE"$'\n'"$BEFORE" ] ||
    fail "shallow $CHANNEL: the clone was fetched or moved"
  printf '%s\n' "$BEFORE" >"$CLONE/.fake-deployed"
  git_quiet -C "$CLONE" fetch --unshallow
  run_subject "$CLONE" "$CHANNEL"
  expect_status 0 "unshallowed $CHANNEL"
  expect_no_stderr "unshallowed $CHANNEL"
  if [ "$CHANNEL" = release ]; then
    expect_first_line "UPDATED $(head_of "$CLONE" "$BEFORE")..$RELEASE" "unshallowed release"
    expect_listed "NOT_IN_RELEASE $RELEASE..$(head_of "$CLONE" "$BEFORE")
$(git -C "$CLONE" log --oneline --no-decorate "$RELEASE..$BEFORE")" "unshallowed release"
    expect_deployed "unshallowed release" "--all --at refs/tags/$RELEASE"
  else
    expect_first_line "UPDATED $(head_of "$CLONE" "$BEFORE")..$(head_of "$SEED" HEAD)" "unshallowed main"
    expect_deployed "unshallowed main"
  fi
done

# A git that cannot say whether the clone is shallow, or answers neither true nor false, as one from before the question
# was known repeats it, is a named failure, never a complete clone.
begin_case 'shallow answer git cannot give'
new_clone
for ANSWER in "3|git rev-parse exited 3 and printed nothing" "1|git answered no" "0|git answered ''"; do
  PATH="$WRAPPER:$PATH" FAKE_GIT_SILENT="rev-parse --is-shallow-repository=>${ANSWER%%|*}" run_subject "$CLONE" main
  expect_failed "FAILED cannot read whether $CLONE is a shallow clone: ${ANSWER#*|}" "shallow answer ${ANSWER%%|*}"
  expect_nothing_run "shallow answer ${ANSWER%%|*}"
done

# A git that floods its stderr is quoted by the start of what it said, ending in "..." where it is cut, in each line that
# quotes it. A stand-in for git answers the form FAKE_GIT_FLOOD names with a first line, far more after it than the
# update reads, and exit 3.
begin_case 'git floods its stderr where the update reads it'
cat >"$WRAPPER/git" <<EOF
#!/usr/bin/env bash
if [[ " \$* " == *" \$FAKE_GIT_FLOOD "* ]]; then
  { echo "error: said first"; head -c 200000 /dev/zero | tr '\\0' y; } >&2
  exit 3
fi
exec "$(command -v git)" "\$@"
EOF
FLOOD="error: said first $(head -c 482 /dev/zero | tr '\0' y)..."
new_clone
for QUOTED in "rev-parse --local-env-vars|cannot list git's repository-selecting variables" \
  "status --porcelain|git status failed" \
  "show-ref --verify|cannot look up refs/heads/main"; do
  PATH="$WRAPPER:$PATH" FAKE_GIT_FLOOD=${QUOTED%%|*} run_subject "$CLONE" main
  expect_status 1 "flood from git ${QUOTED%%|*}"
  expect_no_stderr "flood from git ${QUOTED%%|*}"
  [ "$OUTPUT" = "FAILED ${QUOTED#*|}: $FLOOD" ] || fail "flood from git ${QUOTED%%|*}: got: ${OUTPUT:0:900}"
  expect_not_deployed "flood from git ${QUOTED%%|*}"
done
BEFORE=$(git -C "$CLONE" rev-parse refs/heads/main)
publish "change a flooding git log cannot list"
AFTER=$(git -C "$SEED" rev-parse HEAD)
PATH="$WRAPPER:$PATH" FAKE_GIT_FLOOD="log --oneline --no-decorate" run_subject "$CLONE" main
expect_status 0 "flood from git log"
expect_listed "UNLISTED $BEFORE..$AFTER $FLOOD" "flood from git log"
new_clone
publish "change whose short name a flooding git cannot give"
PATH="$WRAPPER:$PATH" FAKE_GIT_FLOOD="rev-parse --short" run_subject "$CLONE" main
expect_status 1 "flood from git rev-parse --short"
[ "$OUTPUT" = "FAILED cannot read the short name of main after the fast-forward: $FLOOD" ] ||
  fail "flood from git rev-parse --short: got: ${OUTPUT:0:900}"

# So is a program whose stderr the update reads together with its output: git archive and tar, which write main's tree
# out when the clone is on another one, and the switch back to the branch the clone was found on. The files git names
# where it refuses the fast-forward are the user's to move, so each is listed, however many there are.
begin_case 'a step floods the output the update reads whole'
UNWRITTEN="FAILED cannot write main's tree out to read the pin with its deploy.py:"
new_clone
checkout_branch_deployer topic
PATH="$WRAPPER:$PATH" FAKE_GIT_FLOOD="archive" run_subject "$CLONE" main
expect_status 1 "flood from git archive"
expect_no_stderr "flood from git archive"
[ "$OUTPUT" = "$UNWRITTEN $FLOOD" ] || fail "flood from git archive: got: ${OUTPUT:0:900}"
expect_nothing_run "flood from git archive"
TAR_WRAPPER="$FIXTURE/tar wrapper"
mkdir -p "$TAR_WRAPPER"
cat >"$TAR_WRAPPER/tar" <<'EOF'
#!/usr/bin/env bash
{ echo "error: said first"; head -c 200000 /dev/zero | tr '\0' y; } >&2
exit 2
EOF
chmod +x "$TAR_WRAPPER/tar"
PATH="$TAR_WRAPPER:$PATH" run_subject "$CLONE" main
expect_status 1 "flood from tar"
expect_no_stderr "flood from tar"
[ "$OUTPUT" = "$UNWRITTEN $FLOOD" ] || fail "flood from tar: got: ${OUTPUT:0:900}"
expect_nothing_run "flood from tar"
new_clone
git_quiet -C "$CLONE" checkout -b topic
for NUMBER in $(seq 101 140); do
  printf 'added\n' >"$SEED/added in the way of the update $NUMBER.txt"
  printf 'untracked copy\n' >"$CLONE/added in the way of the update $NUMBER.txt"
done
git_quiet -C "$SEED" add .
publish "files an untracked copy is in the way of"
PATH="$WRAPPER:$PATH" FAKE_GIT_FLOOD="switch --quiet --no-overwrite-ignore topic" run_subject "$CLONE" main
expect_status 1 "flood from the switch back"
expect_first_line "NOT_FAST_FORWARD" "flood from the switch back"
expect_no_stderr "flood from the switch back"
for NUMBER in $(seq 101 140); do
  grep -q -F -e "added in the way of the update $NUMBER.txt" <<<"$OUTPUT" ||
    fail "flood from the switch back: file $NUMBER in the way not listed: ${OUTPUT:0:900}"
done
grep -qxF "still on main: cannot switch back to topic: $FLOOD" <<<"$OUTPUT" ||
  fail "flood from the switch back: got: ${OUTPUT: -900}"
expect_not_deployed "flood from the switch back"

echo "update.sh refs tests passed"
