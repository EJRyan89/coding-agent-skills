#!/usr/bin/env bash
set -Eeuo pipefail

# The script as the deployer installs it: what it runs from the clone, and the ejryan89-skill-core beside it.
# test_update_fixture.sh makes the fixture and the helpers every update.sh suite shares.
# shellcheck source=skills/update-coding-agent-skills/scripts/test_update_fixture.sh
source "$(dirname "$0")/test_update_fixture.sh"

# The cases start from a release the next patch release does not cross, v6.0.0, with a commit after it.
publish_through v4.0.0
publish "sixth major"
tag_upstream v6.0.0
publish "after the sixth major"

# An installation as the deployer lays it out under the skills folder the first argument names: the update skill's
# scripts but its suites, and ejryan89-skill-core's scripts beside it unless the second argument is "without the core".
install_update() {
  mkdir -p "$1/update-coding-agent-skills/scripts"
  for SCRIPT in "$SCRIPT_DIR/"*; do
    case "${SCRIPT##*/}" in
      test_*) ;;
      *) [ ! -f "$SCRIPT" ] || cp -- "$SCRIPT" "$1/update-coding-agent-skills/scripts/" ;;
    esac
  done
  if [ "${2:-}" != "without the core" ]; then
    mkdir -p "$1/ejryan89-skill-core/scripts"
    for MODULE in "$SCRIPT_DIR/../../ejryan89-skill-core/scripts/"*.py; do
      case "${MODULE##*/}" in
        test_*) ;;
        *) cp -- "$MODULE" "$1/ejryan89-skill-core/scripts/" ;;
      esac
    done
  fi
}

# update.sh runs nothing from the clone but deploy.py at its root, so a later release may move any other file.
begin_case 'clone paths'
FROM_CLONE=$(grep -o -E '\$\{?CLONE\}?/[^" ]*' "$SUBJECT" | sort -u)
[ "$FROM_CLONE" = "\$CLONE/deploy.py" ] || fail "clone paths: update.sh names other paths in the clone: $FROM_CLONE"

# An installed script reads releases with the ejryan89-skill-core deployed beside it, so a clone already holding a
# release that moved ejryan89-skill-core, pulled by hand before the update, still updates to it.
begin_case 'helper moved in the clone'
new_clone
BEFORE=$(head_of "$CLONE" HEAD)
git_quiet -C "$SEED" mv skills/ejryan89-skill-core skills/moved-core
git_quiet -C "$SEED" commit -m "move the core"
git_quiet -C "$SEED" push origin main
tag_upstream v6.0.1
git_quiet -C "$CLONE" pull --ff-only
[ ! -e "$CLONE/skills/ejryan89-skill-core" ] || fail "helper moved in the clone: the clone still holds the core"
INSTALLED_SKILLS="$FIXTURE/installed (moved core)/skills"
install_update "$INSTALLED_SKILLS"
SUBJECT="$INSTALLED_SKILLS/update-coding-agent-skills/scripts/update.sh" run_subject "$CLONE" release
expect_status 0 "helper moved in the clone"
expect_first_line "UPDATED $BEFORE..v6.0.1" "helper moved in the clone"
expect_no_stderr "helper moved in the clone"
expect_deployed "helper moved in the clone" "--all --at refs/tags/v6.0.1"

# An installation without ejryan89-skill-core beside it is a named failure before the clone is read.
begin_case 'no core beside the script'
new_clone
INSTALLED_SKILLS="$FIXTURE/installed (no core)/skills"
install_update "$INSTALLED_SKILLS" "without the core"
SUBJECT="$INSTALLED_SKILLS/update-coding-agent-skills/scripts/update.sh" run_subject "$CLONE" release
# The core's flat_output.py is required first, since every line the update prints from another program's output, a
# refusal of the temporary directory included, goes through it.
MISSING_CORE=flat_output.py
expect_failed "FAILED no ejryan89-skill-core $MISSING_CORE deployed beside update.sh: " "no core beside the script"
expect_nothing_run "no core beside the script"

# A folder in the place of the core's script, and a link to nothing there, are named as what they are: the folder as
# no file, the link as nothing there, never the folder as missing.
begin_case 'core script of another kind'
new_clone
INSTALLED_SKILLS="$FIXTURE/installed (core folder)/skills"
install_update "$INSTALLED_SKILLS"
CORE_SCRIPT="$INSTALLED_SKILLS/ejryan89-skill-core/scripts/$MISSING_CORE"
rm -f -- "$CORE_SCRIPT"
mkdir -- "$CORE_SCRIPT"
SUBJECT="$INSTALLED_SKILLS/update-coding-agent-skills/scripts/update.sh" run_subject "$CLONE" release
expect_failed "FAILED ejryan89-skill-core $MISSING_CORE beside update.sh at " "core script folder"
case "$OUTPUT" in
  *"/$MISSING_CORE is not a file") ;;
  *) fail "core script folder: the folder was not named as no file: $OUTPUT" ;;
esac
expect_nothing_run "core script folder"
case "${OSTYPE:-}" in
  msys* | cygwin*) ;;
  *)
    rmdir -- "$CORE_SCRIPT"
    ln -s "nowhere" "$CORE_SCRIPT"
    SUBJECT="$INSTALLED_SKILLS/update-coding-agent-skills/scripts/update.sh" run_subject "$CLONE" release
    expect_failed "FAILED no ejryan89-skill-core $MISSING_CORE deployed beside update.sh: " "core script link to nothing"
    expect_nothing_run "core script link to nothing"
    ;;
esac

# A remote_refs.py that fails on its own, never origin's failure, here an installed copy whose import fails, one that
# prints nothing, and one that ends with run_main's FAILED line for an unhandled error, never reads as success or as a
# fetch origin refused: the update stops with one FAILED line naming remote_refs.py and the command, and deploys
# nothing. FETCH_FAILED is kept for its ORIGIN_FAILED line alone.
begin_case 'remote_refs.py fails on its own'
CHECKS='import sys
if sys.argv[1] == "shadows":
    print("CHECKED")'
for BROKEN in 'shadows|printed no result: Traceback (most recent call last): |import not_a_module_anywhere' \
  "fetch|printed no result: remote_refs.py printed nothing|$CHECKS" \
  "fetch|failed: RuntimeError: broken|$CHECKS
else:
    print(\"FAILED RuntimeError: broken\")
    sys.exit(1)"; do
  COMMAND=${BROKEN%%|*}
  REST=${BROKEN#*|}
  EXPECTED="FAILED remote_refs.py $COMMAND ${REST%%|*}"
  new_clone
  FETCHED=$(git -C "$CLONE" rev-parse origin/main)
  publish "change while remote_refs.py $COMMAND fails on its own"
  INSTALLED_SKILLS="$FIXTURE/installed (broken $COMMAND $(cksum <<<"$BROKEN" | cut -d' ' -f1))/skills"
  install_update "$INSTALLED_SKILLS"
  printf '%s\n' "${REST#*|}" >"$INSTALLED_SKILLS/update-coding-agent-skills/scripts/remote_refs.py"
  SUBJECT="$INSTALLED_SKILLS/update-coding-agent-skills/scripts/update.sh" run_subject "$CLONE" main
  expect_failed "$EXPECTED" "$COMMAND failing on its own"
  case "$EXPECTED" in
    *"Traceback (most recent call last): ")
      [[ "$OUTPUT" == *"ModuleNotFoundError: No module named 'not_a_module_anywhere'" ]] ||
        fail "$COMMAND failing on its own: its stderr is not the reason: $OUTPUT"
      ;;
  esac
  [ "$(git -C "$CLONE" rev-parse origin/main)" = "$FETCHED" ] || fail "$COMMAND failing on its own: fetched"
  expect_not_deployed "$COMMAND failing on its own"
done

# A tag named like a branch that the fetch brought, as one origin publishes in another case after the check, which no
# refspec can leave out, stops the update before anything reads main, naming the tag as the clone's.
begin_case 'fetch brings a shadowing tag'
new_clone
BEFORE=$(git -C "$CLONE" rev-parse refs/heads/main)
publish "change while the fetch brings a shadowing tag"
INSTALLED_SKILLS="$FIXTURE/installed (fetch brings a shadowing tag)/skills"
install_update "$INSTALLED_SKILLS"
printf '%s\n' "$CHECKS" 'else:' '    print("IN_CLONE refs/tags/MAIN")' '    print("FETCHED")' \
  >"$INSTALLED_SKILLS/update-coding-agent-skills/scripts/remote_refs.py"
SUBJECT="$INSTALLED_SKILLS/update-coding-agent-skills/scripts/update.sh" run_subject "$CLONE" main
expect_status 1 "fetch brings a shadowing tag"
[ "$OUTPUT" = "TAG_SHADOWS_BRANCH"$'\n'"refs/tags/MAIN in the clone" ] ||
  fail "fetch brings a shadowing tag: expected TAG_SHADOWS_BRANCH and the clone's tag, got: $OUTPUT"
expect_no_stderr "fetch brings a shadowing tag"
[ "$(git -C "$CLONE" rev-parse refs/heads/main)" = "$BEFORE" ] || fail "fetch brings a shadowing tag: main moved"
expect_not_deployed "fetch brings a shadowing tag"

# A release tag that cannot be read after the tags named it, here deleted by a git wrapper just before update.sh reads
# its commit, is a named failure that ends with git's reason.
begin_case 'release commit unreadable'
new_clone
TAG_WRAPPER="$FIXTURE/tag wrapper"
mkdir -p "$TAG_WRAPPER"
cat >"$TAG_WRAPPER/git" <<EOF
#!/usr/bin/env bash
case " \$* " in
  *" rev-parse --verify refs/tags/v6.0.1^{commit} "*) "$(command -v git)" -C "$CLONE" tag -d v6.0.1 >/dev/null ;;
esac
exec "$(command -v git)" "\$@"
EOF
chmod +x "$TAG_WRAPPER/git"
PATH="$TAG_WRAPPER:$PATH" run_subject "$CLONE" release
expect_failed "FAILED cannot read the commit of refs/tags/v6.0.1: fatal: Needed a single revision"   "release commit unreadable"
expect_not_deployed "release commit unreadable"

# A release_tags.py that prints nothing is named as one, never with an empty reason, whether it is asked for the release
# reaching a commit or for the releases naming the update's own pin; one that fails on stderr alone, here an import that
# fails, is named with its stderr, and one that exits nonzero printing nothing at all is named with its exit status.
# Python states its error last, so one that says more than a reason holds is named by its end, after "...", and one whose
# answer is longer than that by the answer's start.
# Each stops the update before anything is merged or deployed.
begin_case 'release_tags.py answers nothing'
for BROKEN in "release|reaching origin/main: release_tags.py printed nothing|" \
  "release|reaching origin/main: release_tags.py exited 3 and printed nothing|raise SystemExit(3)" \
  "main|naming the pinned commit |" \
  "release|reaching origin/main: Traceback (most recent call last): |import not_a_module_anywhere" \
  "release|reaching origin/main: said ...yyy|import sys; print('said'); sys.exit('y' * 200000 + ' last words')" \
  "release|reaching origin/main: said yyy|print('said ' + 'y' * 200000)"; do
  CHANNEL=${BROKEN%%|*}
  REST=${BROKEN#*|}
  new_clone
  INSTALLED_SKILLS="$FIXTURE/installed (release_tags $(cksum <<<"$BROKEN" | cut -d' ' -f1))/skills"
  install_update "$INSTALLED_SKILLS"
  printf '%s\n' "${REST#*|}" >"$INSTALLED_SKILLS/ejryan89-skill-core/scripts/release_tags.py"
  EXPECTED="FAILED cannot read the release tags ${REST%%|*}"
  if [ "$CHANNEL" = main ]; then
    # The update's own pin, whose releases are read before the fetch.
    PINNED=$(git -C "$CLONE" rev-parse HEAD)
    printf '%s\nrefs/tags/v6.0.0\n' "$PINNED" >"$CLONE/.fake-deployed"
    EXPECTED+="$PINNED: release_tags.py printed nothing"
  fi
  FETCHED=$(git -C "$CLONE" rev-parse origin/main)
  publish "change while release_tags.py answers nothing on $CHANNEL"
  SUBJECT="$INSTALLED_SKILLS/update-coding-agent-skills/scripts/update.sh" run_subject "$CLONE" "$CHANNEL"
  expect_failed "$EXPECTED" "release_tags.py answers nothing on $CHANNEL"
  case "$EXPECTED" in
    *"said ...yyy")
      [[ "$OUTPUT" == *"yyy last words" ]] && [ "${#OUTPUT}" -lt 700 ] ||
        fail "release_tags.py floods stderr: not named by the end of it: ${OUTPUT:0:900}"
      ;;
    *": said yyy")
      [ "$OUTPUT" = "$EXPECTED$(head -c 492 /dev/zero | tr '\0' y)..." ] ||
        fail "release_tags.py floods its answer: not named by the start of it: ${OUTPUT:0:900}"
      ;;
    *"Traceback (most recent call last): ")
      [[ "$OUTPUT" == *"ModuleNotFoundError: No module named 'not_a_module_anywhere'" ]] ||
        fail "release_tags.py fails on stderr alone: its stderr is not the reason: $OUTPUT"
      ;;
    *) [ "$OUTPUT" = "$EXPECTED" ] || fail "release_tags.py answers nothing on $CHANNEL: got: $OUTPUT" ;;
  esac
  expect_not_deployed "release_tags.py answers nothing on $CHANNEL"
done

# Where the platform has user ids, a private_folder.py that prints nothing is named as one: one that exits 0 named no
# temporary directory, and one that fails on stderr alone, here an import that fails, leaves that stderr on the
# update's own stderr, since no temporary file can keep it yet. Either stops the update before anything is run. One that
# prints more than a reason holds is named by the start of it.
case "${OSTYPE:-}" in
  msys* | cygwin*) ;;
  *)
    begin_case 'private_folder.py answers nothing'
    NAMED_NONE="FAILED private_folder.py named no temporary directory: private_folder.py printed nothing"
    EXITED="FAILED cannot make update.sh's temporary files: private_folder.py exited 1 and printed nothing on stdout"
    CUT="$(head -c 500 /dev/zero | tr '\0' y)..."
    for BROKEN in "$NAMED_NONE|" "$EXITED|import not_a_module_anywhere" \
      "${NAMED_NONE%private_folder.py printed nothing}$CUT|print('y' * 200000)" \
      "${EXITED%%private_folder.py exited*}${CUT:7}|import sys; print('FAILED ' + 'y' * 200000); sys.exit(1)"; do
      new_clone
      INSTALLED_SKILLS="$FIXTURE/installed (private_folder $(cksum <<<"$BROKEN" | cut -d' ' -f1))/skills"
      install_update "$INSTALLED_SKILLS"
      printf '%s\n' "${BROKEN#*|}" >"$INSTALLED_SKILLS/ejryan89-skill-core/scripts/private_folder.py"
      SUBJECT="$INSTALLED_SKILLS/update-coding-agent-skills/scripts/update.sh" run_subject "$CLONE" main
      expect_status 1 "private_folder.py answers nothing"
      [ "$OUTPUT" = "${BROKEN%%|*}" ] || fail "private_folder.py answers nothing: got: $OUTPUT"
      if [[ "${BROKEN#*|}" != *not_a_module_anywhere ]]; then
        expect_no_stderr "private_folder.py answers nothing"
      else
        grep -q -F -e "ModuleNotFoundError: No module named 'not_a_module_anywhere'" "$FIXTURE/stderr" ||
          fail "private_folder.py fails on stderr alone: its stderr not shown: $(<"$FIXTURE/stderr")"
      fi
      expect_nothing_run "private_folder.py answers nothing"
    done
    ;;
esac

# A flat_output.py that fails never lets the text it was given through: the update prints, in the text's place, that it
# is not shown and why. Here an installed copy prints what it was given, as it came, and exits 3, and git status fails
# with an error holding ESC and U+202E, which a stand-in for git prints.
begin_case 'flat_output.py fails'
new_clone
INSTALLED_SKILLS="$FIXTURE/installed (flat_output fails)/skills"
install_update "$INSTALLED_SKILLS"
printf '%s\n' 'import sys' 'sys.stdout.write(sys.stdin.read())' 'sys.exit(3)' \
  >"$INSTALLED_SKILLS/ejryan89-skill-core/scripts/flat_output.py"
STATUS_SHIM="$FIXTURE/status shim"
mkdir -p "$STATUS_SHIM"
cat >"$STATUS_SHIM/git" <<EOF
#!/usr/bin/env bash
case " \$* " in
  *" status --porcelain "*) printf 'error: \\033[2J\\342\\200\\256\\n' >&2; exit 1 ;;
esac
exec "$(command -v git)" "\$@"
EOF
chmod +x "$STATUS_SHIM/git"
PATH="$STATUS_SHIM:$PATH" SUBJECT="$INSTALLED_SKILLS/update-coding-agent-skills/scripts/update.sh" \
  run_subject "$CLONE" main
expect_status 1 "flat_output.py fails"
expect_no_stderr "flat_output.py fails"
[ "$OUTPUT" = "FAILED git status failed: (text not shown: flat_output.py exited 3)" ] ||
  fail "flat_output.py fails: got: $OUTPUT"
expect_nothing_run "flat_output.py fails"
# The lines below a status line fail closed the same way: a changed file whose name holds U+202E is listed below
# DIRTY only as a line that says the lines are not shown. Windows refuses a file name holding ESC.
printf 'edit\n' >>"$CLONE/notes.txt"
git_quiet -C "$CLONE" mv notes.txt $'notes \342\200\256.txt'
SUBJECT="$INSTALLED_SKILLS/update-coding-agent-skills/scripts/update.sh" run_subject "$CLONE" main
expect_status 1 "flat_output.py fails on lines"
expect_no_stderr "flat_output.py fails on lines"
[ "$OUTPUT" = $'DIRTY\n(lines not shown: flat_output.py exited 3)' ] ||
  fail "flat_output.py fails on lines: got: $OUTPUT"
expect_nothing_run "flat_output.py fails on lines"

# Started by a bash named by its path, in an environment whose PATH holds no bash, the update runs its temporary copy
# with the bash that started it, deploys, and removes the copy. Git Bash's PATH is built from its own folders, so the
# case runs where the platform's PATH can be rebuilt without bash.
case "${OSTYPE:-}" in
  msys* | cygwin*) ;;
  *)
    begin_case 'no bash on PATH'
    new_clone
    install_update "$FIXTURE/installed (no bash on PATH)/skills"
    INSTALLED="$FIXTURE/installed (no bash on PATH)/skills/update-coding-agent-skills"
    NO_BASH="$FIXTURE/no bash on PATH"
    mkdir -p "$NO_BASH" "$FIXTURE/no bash tmp"
    IFS=: read -r -a FOLDERS <<<"$PATH"
    for FOLDER in "${FOLDERS[@]}"; do
      for PROGRAM in "$FOLDER"/*; do
        NAME=${PROGRAM##*/}
        if [ "$NAME" != bash ] && [ -f "$PROGRAM" ] && [ -x "$PROGRAM" ] && [ ! -e "$NO_BASH/$NAME" ]; then
          ln -s -- "$PROGRAM" "$NO_BASH/$NAME"
        fi
      done
    done
    [ -z "$(PATH="$NO_BASH" type -P bash || true)" ] || fail "no bash on PATH: a bash is still on the PATH"
    export FAKE_DEPLOY_LOG="$FIXTURE/deploy-$case_number.log"
    : >"$FAKE_DEPLOY_LOG"
    set +e
    OUTPUT=$(TMPDIR="$FIXTURE/no bash tmp" PATH="$NO_BASH" FAKE_DEPLOY_RECORD="$CLONE/.fake-deployed" \
      "$BASH" "$INSTALLED/scripts/update.sh" "$CLONE" main 2>"$FIXTURE/stderr")
    status=$?
    set -e
    expect_status 0 "no bash on PATH"
    expect_no_stderr "no bash on PATH"
    expect_deployed "no bash on PATH"
    [ -z "$(ls -A "$FIXTURE/no bash tmp")" ] ||
      fail "no bash on PATH: temporary copy left behind: $(ls -A "$FIXTURE/no bash tmp")"
    ;;
esac

# A Python the update cannot start, as Windows' Microsoft Store placeholder is, stops it before any step, with the
# interpreter's own words: they cannot go through flat_output.py, which needs that Python, so each byte outside
# printable ASCII, here ESC and U+202E, is shown as a space, and runs of spaces as one.
begin_case 'Python cannot start'
new_clone
case "${OSTYPE:-}" in
  msys* | cygwin*) STARTED=python ;;
  *) STARTED=python3 ;;
esac
NO_PYTHON="$FIXTURE/python cannot start"
mkdir -p "$NO_PYTHON"
for NAME in python python3; do
  printf '%s\n' '#!/usr/bin/env bash' \
    "printf 'Python was not found; run without arguments \\033[2Jto install it.\\342\\200\\256\\n' >&2" 'exit 49' \
    >"$NO_PYTHON/$NAME"
  chmod +x "$NO_PYTHON/$NAME"
done
mkdir -p "$FIXTURE/python tmp"
TMPDIR="$FIXTURE/python tmp" PATH="$NO_PYTHON:$PATH" run_subject "$CLONE" main
expect_status 1 "Python cannot start"
expect_no_stderr "Python cannot start"
NOT_STARTED="FAILED $STARTED cannot start: it exited 49: Python was not found; run without arguments [2Jto install it."
[ "$OUTPUT" = "$NOT_STARTED" ] || fail "Python cannot start: got: $OUTPUT"
expect_nothing_run "Python cannot start"
[ -z "$(ls -A "$FIXTURE/python tmp")" ] ||
  fail "Python cannot start: temporary copy left behind: $(ls -A "$FIXTURE/python tmp")"
# One that says more than a reason holds is named by the end of it, where Python states its error, after "...".
for NAME in python python3; do
  printf '%s\n' '#!/usr/bin/env bash' \
    "{ head -c 200000 /dev/zero | tr '\\0' y; echo ' last words'; } >&2" 'exit 1' >"$NO_PYTHON/$NAME"
done
TMPDIR="$FIXTURE/python tmp" PATH="$NO_PYTHON:$PATH" run_subject "$CLONE" main
expect_status 1 "Python floods its errors"
expect_no_stderr "Python floods its errors"
[ "$OUTPUT" = "FAILED $STARTED cannot start: it exited 1: ...$(head -c 489 /dev/zero | tr '\0' y) last words" ] ||
  fail "Python floods its errors: got: ${OUTPUT:0:900}"
expect_nothing_run "Python floods its errors"

# WSL's bash cannot open a clone named by a Windows path, which is what a Windows deployment renders, so the update
# refuses it before any step and names Git Bash; the same path outside WSL is read as any other clone path. WSL reads
# only a POSIX-absolute path, with one leading slash, as the clone's own, so it refuses any other: a drive letter, a
# UNC root, which a deployment from a network share records with two leading slashes, and a relative path.
case "${OSTYPE:-}" in
  msys* | cygwin*) ;;
  *)
    begin_case 'WSL and a Windows clone'
    mkdir -p "$FIXTURE/wsl tmp"
    for WINDOWS_CLONE in 'C:\src\coding-agent-skills' 'd:/work/coding agent skills' '//server/share/skills' \
      '\\server\share\skills' 'coding-agent-skills'; do
      REFUSAL="FAILED WSL's bash updates only a clone named by an absolute POSIX path, and $WINDOWS_CLONE is not one;"
      REFUSAL+=" for a Windows clone, run update.sh with Git Bash"
      TMPDIR="$FIXTURE/wsl tmp" WSL_DISTRO_NAME=Ubuntu run_subject "$WINDOWS_CLONE" main
      expect_failed "$REFUSAL" "WSL and a Windows clone"
      [ "$OUTPUT" = "$REFUSAL" ] || fail "WSL and a Windows clone: expected exactly '$REFUSAL', got: $OUTPUT"
      expect_nothing_run "WSL and a Windows clone"
      [ -z "$(ls -A "$FIXTURE/wsl tmp")" ] ||
        fail "WSL and a Windows clone: temporary copy left behind: $(ls -A "$FIXTURE/wsl tmp")"
      # Under WSL's bash the remedy is Git Bash whatever its Python does, so the refusal comes before the Python check.
      TMPDIR="$FIXTURE/wsl tmp" WSL_DISTRO_NAME=Ubuntu PATH="$NO_PYTHON:$PATH" run_subject "$WINDOWS_CLONE" main
      expect_failed "$REFUSAL" "WSL, a Windows clone, and a Python that cannot start"
      if [ -z "${WSL_DISTRO_NAME:-}" ] && [ ! -e /proc/sys/fs/binfmt_misc/WSLInterop ]; then
        run_subject "$WINDOWS_CLONE" main
        case "$OUTPUT" in
          "FAILED WSL"*) fail "WSL and a Windows clone: refused outside WSL: $OUTPUT" ;;
        esac
      fi
    done
    # The clone's own POSIX path, as WSL names a clone it holds, is updated under WSL as anywhere else.
    new_clone
    WSL_DISTRO_NAME=Ubuntu run_subject "$CLONE" main
    expect_status 0 "WSL and its own clone"
    expect_deployed "WSL and its own clone"
    ;;
esac

# The deploy can back up the installed skill directory the script runs from, and the temporary copy is removed.
begin_case 'self backup'
new_clone
install_update "$FIXTURE/installed (self backup)/skills"
INSTALLED="$FIXTURE/installed (self backup)/skills/update-coding-agent-skills"
mkdir -p "$FIXTURE/tmp"
export FAKE_DEPLOY_LOG="$FIXTURE/deploy-$case_number.log"
: >"$FAKE_DEPLOY_LOG"
set +e
OUTPUT=$(TMPDIR="$FIXTURE/tmp" FAKE_DEPLOY_MOVE="$INSTALLED" bash "$INSTALLED/scripts/update.sh" "$CLONE" main 2>"$FIXTURE/stderr")
status=$?
set -e
expect_status 0 "self backup"
[ -d "$INSTALLED.bak" ] || fail "self backup: installed directory was not moved"
[ -z "$(ls -A "$FIXTURE/tmp")" ] || fail "self backup: temporary copy left behind: $(ls -A "$FIXTURE/tmp")"
expect_deployed "self backup"

echo "update.sh installed script tests passed"
