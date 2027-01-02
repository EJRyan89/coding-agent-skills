#!/usr/bin/env bash
# Fast-forward a coding-agent-skills clone to origin/main, then redeploy it with `deploy.py --all`: on the release
# channel at the highest release tag origin/main holds, through `deploy.py --at refs/tags/<tag>`, and on the main
# channel at main itself.
#
# Usage: update.sh <clone> <release|main> [--channel <release|main>] [--cross-major] [--unpin]
# The second argument is the configured channel, and --channel replaces it for this run.
# Prints one status line first, then details:
#   DIRTY            followed by the tracked files with uncommitted changes
#   PINNED <ref> <commit> alone: `deploy.py check` names the deployment as made with `deploy.py --at <ref>`, which
#                    deployed <commit>, the pin is not the release channel's own, and --unpin was not given; on the
#                    main channel nothing was fetched, and on the release channel the clone was fetched and the pin
#                    is at another commit than the release the update would deploy
#   FETCH_FAILED     followed by Git's error on one line: a call to origin failed; a fetch that failed in the clone
#                    itself, such as a ref Git could not lock, is a FAILED line
#   TAG_SHADOWS_BRANCH followed by each tag named main or origin/main in any case, as "<tag> on origin" or "<tag> in
#                    the clone"; nothing was fetched, or, for a tag the fetch itself brought, nothing after the fetch
#                    ran
#   NO_RELEASE       alone, on the release channel: no release tag reaches origin/main; the clone was fetched
#   MAJOR_UPDATE <current>..<target> followed by the commits it would deploy; origin/main's highest
#                    release tag raises the breaking component (the major, or the minor while the
#                    major is 0) above the release of the commit `deploy.py check` names as deployed,
#                    and --cross-major was not given; <current> is untagged, counted as 0.0.0, when no
#                    release tag reaches that commit, and unknown, which any release raises, when check
#                    names no deployed commit or the clone does not hold it, which a NOT_IN_CLONE line then
#                    names before the commits, or an UNLISTED line when the clone has no local main either
#   CHECKOUT_FAILED  followed by Git's error from switching to main
#   NOT_FAST_FORWARD followed by the commits main has that origin/main lacks, found before switching branches;
#                    or by Git's error when Git refuses the fast-forward itself, after which the clone is
#                    switched back to the branch it was found on, or a "still on main:" line says why not
#   UP_TO_DATE <sha> or UPDATED <old>..<new> on the main channel, followed by the pulled commits;
#   UP_TO_DATE <tag> or UPDATED <old>..<tag> on the release channel, where <old> is the deployed commit, or unknown
#                    when check names none or the clone does not hold it, followed by
#                    NOT_IN_CLONE <commit> when the clone does not hold the deployed commit check names, as when it
#                    was on a branch since deleted and pruned, so what the release adds to it and drops from it
#                    cannot be read, then by the commits the release adds to the deployed commit, or to local main
#                    as it was before the fast-forward when <old> is unknown (an UNLISTED line when there was no local
#                    main), and by
#                    NOT_IN_RELEASE <tag>..<old> and the deployed commits the release does not carry, when there are
#                    any; either is followed by CROSSED <current>..<target> when --cross-major accepted a release
#                    boundary, then the deploy output and DEPLOYED, DEPLOY_FAILED <code>, or DEPLOY_PINNED <ref>
#                    <commit> when the deployer refused to replace a deployment made with `deploy.py --at <ref>`,
#                    which deployed <commit>, that check did not name: the clone was updated, and nothing was
#                    deployed
#   FAILED <reason>  alone, before anything is merged or deployed and with the clone on the branch it was found on: a
#                    step failed rather than answering, and the reason names the step and why, with Git's or the
#                    operating system's own words where they failed, such as a clone that is not a repository or is
#                    a shallow one, a Python that cannot start, or WSL's bash given a clone path that is not
#                    POSIX-absolute
# Each list of commits above that git cannot read, or that has no commit to start from, as when check names no deployed
# commit the clone holds and the clone has no local main, is one UNLISTED <range> <reason> line in its place, after any
# status line, never an empty list.
# Each line above that holds text the update takes from git or from a step's own output, a reason, a ref, a branch, a
# listed path or commit, or an error, but the reason a Python that cannot start gave, which ascii_line shows, since
# flat_output.py needs Python too, shows it as ejryan89-skill-core's flat_output.py prints it: each control character,
# such as ESC, as a space, and each invisible character, such as a right-to-left override, as its escape; where
# flat_output.py fails, the text is "(text not shown: flat_output.py exited <code>)", or a "(lines not shown:
# flat_output.py exited <code>)" line in place of the lines, never the text as it came. A reason another program gave is
# cut past 500 characters, "..." standing for the rest; a name and a list of files or commits never are, and nor is
# Git's error below CHECKOUT_FAILED or NOT_FAST_FORWARD, which lists the files in the way. The deploy output is the
# deployer's own, which prints through ejryan89-skill-core's choke points, so it passes through as it came, its errors
# on stderr.
# A stop leaves the clone on the branch it was found on unless a "still on main:" line says otherwise; an update
# switches it to main and leaves it there.
# Exit: 0 deployed; 1 any other status line, or FAILED; 2 usage (the wrong arguments, on stderr).
set -uo pipefail

# The command that runs Python, as the deployer renders it into the skills: python under Git for Windows, where python3
# is often a Microsoft Store placeholder, and python3 elsewhere, where a distribution may install no python command.
case "${OSTYPE:-}" in
  msys* | cygwin*) PYTHON=python ;;
  *) PYTHON=python3 ;;
esac

# Usage is checked before any work, so a usage error never becomes a FAILED line.
usage() {
  echo "usage: update.sh <clone whose main holds deploy.py> <release|main> [--channel <release|main>] [--cross-major]" \
    "[--unpin]" >&2
  exit 2
}
channel_named() {
  case "$1" in
    release | main) ;;
    *) usage ;;
  esac
}
[ "$#" -ge 2 ] || usage
channel_named "$2"
CHANNEL=$2
CHANNEL_GIVEN=
CHANNEL_NEXT=
CROSS_MAJOR=
UNPIN=
for OPTION in "${@:3}"; do
  if [ -n "$CHANNEL_NEXT" ]; then
    channel_named "$OPTION"
    CHANNEL=$OPTION
    CHANNEL_NEXT=
    continue
  fi
  case "$OPTION" in
    --channel) [ -z "$CHANNEL_GIVEN" ] || usage; CHANNEL_GIVEN=1; CHANNEL_NEXT=1 ;;
    --cross-major) [ -z "$CROSS_MAJOR" ] || usage; CROSS_MAJOR=1 ;;
    --unpin) [ -z "$UNPIN" ] || usage; UNPIN=1 ;;
    *) usage ;;
  esac
done
[ -z "$CHANNEL_NEXT" ] || usage

# A Windows deployment renders the clone as a Windows path, which only Git Bash opens. PowerShell's `bash`, the one Codex
# and Copilot CLI run there, may be WSL's, which cannot open it and would run Linux's Python on it, so the update
# refuses that pairing before any step and names the shell that runs it. WSL reads a path as the clone's own only when
# it is POSIX-absolute with one leading slash, so any other is refused rather than a list of Windows spellings: a drive
# letter, and a UNC root, which a deployment from a network share records with two leading slashes and Linux would read
# as another folder.
if [ -n "${WSL_DISTRO_NAME:-}" ] || [ -e /proc/sys/fs/binfmt_misc/WSLInterop ]; then
  case "$1" in
    / | /[!/]*) ;;
    *)
      echo "FAILED WSL's bash updates only a clone named by an absolute POSIX path, and $1 is not one;" \
        "for a Windows clone, run update.sh with Git Bash"
      exit 1
      ;;
  esac
fi

# Another program's output as the update prints it, through ejryan89-skill-core's flat_output.py (FLAT_OUTPUT below),
# so each character shows as on every line a skill's Python prints: a control character, such as ESC, which starts a
# terminal escape, as a space, and an invisible one, such as U+202E, a right-to-left override, as its escape, such as
# \u202e. one_line gives what a command printed on one line, for a FAILED reason or another status line: its lines
# joined by single spaces, blank ones left out, as the deployer prints its errors between blank lines, and cut, with
# "..." where it was, to the length of one reason: its start, or, given reason-end, its end, for a program that states
# its error last. errors_line gives the stderr a failed command left in GIT_ERRORS the same way. whole_name gives a
# name, such as a ref or a folder, on one line and never cut, since the user acts on it; a reason never goes through
# it. shown_lines prints each line of a command's output below a status line, its layout kept and none left out, since
# each names a file or a commit of the user's. Each fails closed: when flat_output.py fails, it gives, in the text's
# place, that the text is not shown and the status flat_output.py exited with, never the text as it came. A reason's
# reader stops at what a reason is taken from, so the printf that feeds it may meet a closed pipe, which is no failure
# and prints nothing.
flat_line() {
  local flat code=0
  flat=$("$PYTHON" -B "$FLAT_OUTPUT" "$1" 2>/dev/null) || code=$?
  if [ "$code" -ne 0 ]; then
    printf '(text not shown: flat_output.py exited %s)' "$code"
    return 0
  fi
  printf '%s' "$flat"
}
one_line() {
  [ -z "$1" ] || printf '%s' "$1" 2>/dev/null | flat_line "${2:-reason}"
}
errors_line() {
  [ ! -s "$GIT_ERRORS" ] || flat_line "${1:-reason}" <"$GIT_ERRORS"
}
whole_name() {
  [ -z "$1" ] || printf '%s' "$1" | flat_line line
}
shown_lines() {
  local shown code=0
  shown=$(printf '%s' "$1" | "$PYTHON" -B "$FLAT_OUTPUT" lines 2>/dev/null) || code=$?
  if [ "$code" -ne 0 ]; then
    printf '(lines not shown: flat_output.py exited %s)\n' "$code"
    return 0
  fi
  printf '%s\n' "$shown"
}

# Whether a regular file is at a path, following links, answered as ejryan89-skill-core's file_presence.refusal_reason
# answers it, since `[ -f ]` alone is false alike for a folder, a link to nothing, and a path a stat cannot examine:
# status 0 when a file is there; 1 when nothing is, a link to nothing or a path below a file included; and 2 when
# something else is, printing "is not a file", or when the stat cannot tell, printing "cannot be examined: <reason>"
# with the operating system's reason. A stat through links finds nothing in the last three cases, and changing into the
# path fails there with the error the stat met, which Bash names last on its line, in English under the C locale.
# Changing into it never blocks, as opening a pipe that appeared there since would, and finds a folder that did.
file_presence() {
  local error
  [ -n "$1" ] || return 1
  [ -f "$1" ] && return 0
  if [ -e "$1" ]; then
    echo "is not a file"
    return 2
  fi
  if error=$(LC_ALL=C; CDPATH=; cd -P -- "$1" 2>&1); then
    echo "is not a file"
    return 2
  fi
  error=${error%$'\r'}
  case "${error##*: }" in
    "No such file or directory" | "Not a directory") return 1 ;;
  esac
  echo "cannot be examined: ${error##*: }"
  return 2
}

# A file the update reads, required as file_presence.require requires one: nothing printed when it is there, and
# otherwise a FAILED line and exit 1, naming it missing with the first reason when nothing is there, and naming what
# file_presence found, after the second, when something else is there or the path cannot be examined, never as missing.
require_file() {
  local reason status
  reason=$(file_presence "$1")
  status=$?
  case "$status" in
    0) return 0 ;;
    1) echo "FAILED $2" ;;
    *) echo "FAILED $3 $reason" ;;
  esac
  exit 1
}

# ejryan89-skill-core's scripts, as the deployment that installed this script put them beside it, found from the
# folder the script was copied from once it runs from its temporary copy below. flat_output.py is required first, since
# every line the update prints from another program's output goes through it, a refusal of the temporary directory
# included.
if [ "${UPDATE_SKILLS_COPY:-}" = "$0" ]; then
  CORE_SCRIPTS="$UPDATE_SKILLS_SCRIPTS/../../ejryan89-skill-core/scripts"
else
  CORE_SCRIPTS="$(dirname -- "$0")/../../ejryan89-skill-core/scripts"
fi
FLAT_OUTPUT="$CORE_SCRIPTS/flat_output.py"
require_file "$FLAT_OUTPUT" "no ejryan89-skill-core flat_output.py deployed beside update.sh: $FLAT_OUTPUT" \
  "ejryan89-skill-core flat_output.py beside update.sh at $FLAT_OUTPUT"

# Every later step runs Python, and flat_output.py, which shows another program's text, needs it too, so a Python that
# cannot start, such as Windows' Microsoft Store placeholder, would hide each step's error behind flat_output.py's
# failure. The update checks first that it starts, once, before its copy runs, and otherwise stops with the
# interpreter's own words, shown without Python: each byte outside printable ASCII, such as ESC or a byte of U+202E, as
# a space, and each run of spaces as one, so no control or invisible character reaches the terminal, and cut as
# one_line's reason-end cuts it.
ascii_line() {
  local shown
  shown=$(printf '%s' "$1" | LC_ALL=C tr -c '[:print:]' ' ' | LC_ALL=C tr -s ' ' | sed -e 's/^ //' -e 's/ $//')
  if [ "${#shown}" -gt 500 ]; then
    shown=${shown: -500}
    shown="...${shown# }"
  fi
  printf '%s' "$shown"
}
if [ "${UPDATE_SKILLS_COPY:-}" != "$0" ]; then
  STARTED_CODE=0
  STARTED=$("$PYTHON" -B -c '' </dev/null 2>&1 >/dev/null) || STARTED_CODE=$?
  if [ "$STARTED_CODE" -ne 0 ]; then
    STARTED=$(ascii_line "$STARTED")
    echo "FAILED $PYTHON cannot start: it exited $STARTED_CODE${STARTED:+: $STARTED}"
    exit 1
  fi
fi

# Bash keeps its script open while running, and Windows refuses to rename a directory holding an open
# file, so the deploy below could not back up this skill's own directory. Run from a temporary copy.
# Every temporary file is named from a template under TMPDIR, as macOS's mktemp, given no template, takes the user's
# temporary folder ahead of TMPDIR. Where the platform has user ids, ejryan89-skill-core's private_folder.py judges that
# folder first and names it resolved through every link, or refuses one whose folders another account could rename,
# which could otherwise swap this script's copy between the cp and the exec; on Windows it lies under the user's profile.
# Its answer, and its refusal, are its stdout alone: what the interpreter writes to stderr on a good run, as under
# PYTHONVERBOSE, is never read as part of either. No temporary file can keep that stderr before the folder is judged, so
# it goes to the update's own stderr, where it names why a run that printed nothing failed.
TEMPORARY="${TMPDIR:-/tmp}"
case "${OSTYPE:-}" in
  msys* | cygwin*) ;;
  *)
    PRIVATE_FOLDER="$CORE_SCRIPTS/private_folder.py"
    require_file "$PRIVATE_FOLDER" \
      "no ejryan89-skill-core private_folder.py deployed beside update.sh: $PRIVATE_FOLDER" \
      "ejryan89-skill-core private_folder.py beside update.sh at $PRIVATE_FOLDER"
    JUDGED_CODE=0
    JUDGED=$("$PYTHON" -B "$PRIVATE_FOLDER" temporary-directory "$TEMPORARY") || JUDGED_CODE=$?
    if [ "$JUDGED_CODE" -ne 0 ]; then
      REFUSAL=$(one_line "$JUDGED")
      REFUSAL=${REFUSAL#FAILED }
      echo "FAILED cannot make update.sh's temporary files:" \
        "${REFUSAL:-private_folder.py exited $JUDGED_CODE and printed nothing on stdout}"
      exit 1
    fi
    case "$JUDGED" in
      'TEMPORARY_DIRECTORY '?*) TEMPORARY=${JUDGED#TEMPORARY_DIRECTORY } ;;
      *)
        NAMED=$(one_line "$JUDGED")
        echo "FAILED private_folder.py named no temporary directory: ${NAMED:-private_folder.py printed nothing}"
        exit 1
        ;;
    esac
    ;;
esac
TEMPLATE="${TEMPORARY%/}/update-skills.XXXXXXXXXX"
if [ "${UPDATE_SKILLS_COPY:-}" != "$0" ]; then
  if ! COPY=$(mktemp "$TEMPLATE" 2>&1); then
    echo "FAILED cannot create a temporary copy of update.sh: $(one_line "$COPY")"
    exit 1
  fi
  if ! ERROR=$(cp "$0" "$COPY" 2>&1); then
    rm -f -- "$COPY"
    echo "FAILED cannot copy update.sh to $COPY: $(one_line "$ERROR")"
    exit 1
  fi
  # The copy runs in the bash that runs this script, which PATH may not name, as when it was started by its path.
  UPDATE_SKILLS_COPY=$COPY UPDATE_SKILLS_SCRIPTS=$(dirname -- "$0") exec "$BASH" "$COPY" "$@"
fi
DEPLOY_ERRORS=
GIT_ERRORS=
MAIN_COPY=
trap 'rm -f -- "$0" ${DEPLOY_ERRORS:+"$DEPLOY_ERRORS"} ${GIT_ERRORS:+"$GIT_ERRORS"}
  [ -z "$MAIN_COPY" ] || rm -rf -- "$MAIN_COPY"' EXIT
SCRIPTS=$UPDATE_SKILLS_SCRIPTS
unset UPDATE_SKILLS_COPY UPDATE_SKILLS_SCRIPTS

# The deployer's stderr is kept in a file before it is shown, so its refusal to replace a pin can be read below.
if ! DEPLOY_ERRORS=$(mktemp "$TEMPLATE" 2>&1); then
  echo "FAILED cannot create a temporary file for the deployer's errors: $(one_line "$DEPLOY_ERRORS")"
  DEPLOY_ERRORS=
  exit 1
fi
# git's stderr is kept apart from its output, so git_quiet below can tell git's "no" from its failure, and so is each
# Python helper's, so helper below reads its answer from its stdout alone.
if ! GIT_ERRORS=$(mktemp "$TEMPLATE" 2>&1); then
  echo "FAILED cannot create a temporary file for git's errors: $(one_line "$GIT_ERRORS")"
  GIT_ERRORS=
  exit 1
fi

# git's repository-selecting variables, which a git hook exports and a shell may pass on, would point every
# `git -C "$CLONE"` below at another repository, index, or object store: those git clears itself before it works in
# another repository, but for the command-scope settings in its list, and GIT_NAMESPACE. Each is unset in any case, as
# Windows reads a name, so git there takes git_dir as GIT_DIR. ejryan89-skill-core's bounded_process.py leaves the same out of
# every command a skill's Python starts. awk's ENVIRON names each exported variable in the case it was given. A list git
# cannot give would leave every variable in place, so it stops the update.
# Before git first runs, git's trace variables, every name starting GIT_TRACE, and the GIT_REDIRECT_STD* variables with
# which Git for Windows moves a stream elsewhere, are unset, in any case, and trace2's three targets set to 0, which
# outranks a target the system or global configuration names: a trace written to stderr would turn git's quiet no, an
# exit 1 with nothing on stderr, into a failure, and a stream moved away would empty an answer, as the list of
# repository-selecting variables, or join stderr to it. Each read below takes git's stdout alone.
while IFS= read -r NAME; do
  unset "$NAME"
done < <(awk 'BEGIN { for (NAME in ENVIRON) if (toupper(NAME) ~ /^GIT_(TRACE|REDIRECT_STD)/) print NAME }')
export GIT_TRACE2=0 GIT_TRACE2_PERF=0 GIT_TRACE2_EVENT=0
if ! LOCAL_ENV_VARS=$(git rev-parse --local-env-vars 2>"$GIT_ERRORS"); then
  echo "FAILED cannot list git's repository-selecting variables: $(errors_line)"
  exit 1
fi
for NAME in $(printf '%s\n' "$LOCAL_ENV_VARS" | awk '
  { sub(/\r$/, ""); wanted[$0] = 1 }
  END {
    wanted["GIT_NAMESPACE"] = 1
    delete wanted["GIT_CONFIG_PARAMETERS"]
    delete wanted["GIT_CONFIG_COUNT"]
    for (NAME in ENVIRON) if (toupper(NAME) in wanted) print NAME
  }'); do
  unset "$NAME"
done

# What a release tag is, and their order, is ejryan89-skill-core's release_tags.py, the one definition the release notes
# and the upgrade-notes check read too: vMAJOR.MINOR.PATCH and nothing after it, so a pre-release such as v1.0.0-rc.1
# and every other tag are not releases. It runs from the copy of ejryan89-skill-core the deployment that installed this
# script put beside it, never from the clone, whose later commits may move or rename it before the update has deployed
# them. deploy.py at the root of main's tree is the one file the update runs from the clone, and it is required there,
# where it runs, never in the working tree of a branch the clone was left on (require_deploy_py below).
RELEASE_TAGS="$SCRIPTS/../../ejryan89-skill-core/scripts/release_tags.py"
require_file "$RELEASE_TAGS" "no ejryan89-skill-core release_tags.py deployed beside update.sh: $RELEASE_TAGS" \
  "ejryan89-skill-core release_tags.py beside update.sh at $RELEASE_TAGS"

CLONE=$1

# A git command in the clone, read as ejryan89-skill-core's git_client.py reads git's exit status: status 0 when git
# succeeded, GIT_OUT then its output; 1 when git said no, which a --quiet command, merge-base --is-ancestor, and
# symbolic-ref --quiet say only by exiting 1 with nothing on stderr; and 2 for any other failure, such as a clone git
# refuses as of dubious ownership, a broken config, or a warning before exit 1, GIT_REASON then git's error as one line,
# or its exit status when it printed none. So a git that cannot answer is never read as git's no.
GIT_OUT=
GIT_REASON=
git_quiet() {
  local code=0
  GIT_OUT=$(git -C "$CLONE" "$@" 2>"$GIT_ERRORS") || code=$?
  GIT_OUT=$(printf '%s' "$GIT_OUT" | tr -d '\r')
  GIT_REASON=$(errors_line)
  if [ "$code" -eq 0 ]; then
    return 0
  elif [ "$code" -eq 1 ] && [ -z "$GIT_REASON" ]; then
    return 1
  fi
  [ -n "$GIT_REASON" ] || GIT_REASON="git $1 exited $code and printed nothing"
  return 2
}

# The object a ref names, looked up by its full name exactly, read as git_quiet reads git: status 0 with GIT_OUT the
# object, 1 when the ref does not exist, and 2 with GIT_REASON when git cannot answer. rev-parse, and every command
# given a revision, resolves even a full name through git's lookup rules, so with no refs/heads/main a branch whose own
# name is refs/heads/main (refs/heads/refs/heads/main), or a tag so named, would stand in for it. show-ref --verify
# takes the full name only; with --quiet it says whether the ref exists, by its quiet exit 1, and prints nothing, so
# the object is read with a second call, which a ref removed in between fails rather than resolves elsewhere.
ref_object() {
  local found=0
  git_quiet show-ref --verify --quiet "$1" || found=$?
  [ "$found" -eq 0 ] || return "$found"
  if ! git_quiet show-ref --verify --hash "$1"; then
    [ -n "$GIT_REASON" ] || GIT_REASON="git show-ref exited 1 and printed nothing"
    return 2
  fi
}

if ! git_quiet rev-parse --git-dir; then
  echo "FAILED cannot read $CLONE as a git repository: $GIT_REASON"
  exit 1
fi
# The update runs deploy.py in the folder it was given, which is deploy.py at the root of main's tree only when that
# folder is the clone's top folder: a folder inside it, which git reads as the clone too, is refused, naming the folder
# git reads it as. A stated limit: a git folder whose core.worktree names another folder has no prefix, so it passes.
if ! git_quiet rev-parse --show-prefix; then
  echo "FAILED cannot read where $CLONE is in its clone: ${GIT_REASON:-git answered no}"
  exit 1
elif [ -n "$GIT_OUT" ]; then
  echo "FAILED $CLONE is the folder $(whole_name "$GIT_OUT") inside a clone, not the clone's top folder"
  exit 1
fi
# A shallow clone's history ends at its cut, and git answers from what is left: a release tag past the cut reaches no
# branch, a commit main holds reads as one it lacks, and a clone of one branch holds no tag at all. So no question below
# about the pin, a release, or a commit has a true answer in one, and the update stops before the first.
if ! git_quiet rev-parse --is-shallow-repository; then
  echo "FAILED cannot read whether $CLONE is a shallow clone: ${GIT_REASON:-git answered no}"
  exit 1
fi
case "$GIT_OUT" in
  false) ;;
  true)
    echo "FAILED $CLONE is a shallow clone, whose cut history cannot show which releases and commits main holds;" \
      "run 'git fetch --unshallow' in the clone, then retry"
    exit 1
    ;;
  *)
    echo "FAILED cannot read whether $CLONE is a shallow clone: git answered '$(whole_name "$GIT_OUT")'"
    exit 1
    ;;
esac

# A regular file at deploy.py in the root of a tree, read from git, as the update runs deploy.py from main's tree: the
# first argument names the tree or commit, the second the ref it was read from, for the reason. Nothing printed when it
# is there; otherwise a FAILED line and exit 1, naming it missing when the tree holds nothing there, naming the mode git
# records when it holds something else, such as a folder or a link, and naming git's reason when git cannot answer.
# ls-tree lists the tree's root, each entry as "<mode> <type> <object>", a tab, and the path, quoting a path that holds a
# tab or a line break, and only the entry whose path is deploy.py itself counts. It is given no path to match: git reads
# an inherited GIT_ICASE_PATHSPECS or GIT_GLOB_PATHSPECS as pathspec magic, which ls-tree refuses, and would fail on it.
# A stated limit: the tree is git's, and the deployment runs the file on disk, so a deploy.py hidden from the working
# tree by sparse checkout or skip-worktree passes here and fails the deployment after the switch to main.
require_deploy_py() {
  local line entry=
  if ! git_quiet ls-tree --full-tree "$1"; then
    echo "FAILED cannot read deploy.py at the root of $2 in $CLONE: ${GIT_REASON:-git answered no}"
    exit 1
  fi
  while IFS= read -r line; do
    [ "${line#*$'\t'}" != deploy.py ] || entry=${line%%$'\t'*}
  done <<<"$GIT_OUT"
  case "$entry" in
    "") echo "FAILED no deploy.py at the root of $2 in $CLONE" ;;
    "100644 blob "* | "100755 blob "*) return 0 ;;
    *)
      local mode=${entry%% *} kind=${entry#* }
      echo "FAILED deploy.py at the root of $2 in $CLONE is not a file: git holds a ${kind%% *} there, mode $mode"
      ;;
  esac
  exit 1
}

# Untracked files are allowed: Git refuses a fast-forward that would overwrite one. Read without the index refresh a
# status otherwise writes back, so the check never takes the clone's index lock. Its stdout alone is the answer, and its
# exit status alone whether it gave one: a warning on stderr from a status that succeeded is not a changed file.
STATUS_CODE=0
DIRTY=$(git -C "$CLONE" --no-optional-locks status --porcelain --untracked-files=no 2>"$GIT_ERRORS") || STATUS_CODE=$?
if [ "$STATUS_CODE" -ne 0 ]; then
  REASON=$(errors_line)
  echo "FAILED git status failed: ${REASON:-git status exited $STATUS_CODE and printed nothing}"
  exit 1
fi
if [ -n "$DIRTY" ]; then
  echo "DIRTY"
  shown_lines "$DIRTY"
  exit 1
fi

# A Python helper's answer: the script the first argument names, run with the rest, with HELPER_OUT its stdout alone,
# carriage returns removed, and its stderr kept apart in GIT_ERRORS, so what the interpreter writes there on a good
# run, as under PYTHONVERBOSE, is never read as part of the answer. Its exit status is the helper's. HELPER_REASON is
# why an answer the caller cannot read was given, for a FAILED line, with any FAILED that starts it left out: what it
# printed, as one_line gives it, followed by the end of its stderr when it exited nonzero, or, when that is empty,
# that it printed nothing, or that it exited nonzero and printed nothing.
HELPER_OUT=
HELPER_REASON=
helper() {
  local code=0 said
  HELPER_OUT=$("$PYTHON" "$@" </dev/null 2>"$GIT_ERRORS") || code=$?
  HELPER_OUT=$(printf '%s' "$HELPER_OUT" | tr -d '\r')
  HELPER_REASON=$(one_line "$HELPER_OUT")
  if [ "$code" -ne 0 ]; then
    said=$(errors_line reason-end)
    HELPER_REASON+=${HELPER_REASON:+${said:+ }}$said
  fi
  HELPER_REASON=${HELPER_REASON#FAILED }
  if [ -z "$HELPER_REASON" ] && [ "$code" -ne 0 ]; then
    HELPER_REASON="${1##*/} exited $code and printed nothing"
  elif [ -z "$HELPER_REASON" ]; then
    HELPER_REASON="${1##*/} printed nothing"
  fi
  return "$code"
}
# The highest release tag reachable from a commit, or nothing when there is none; when it cannot be read, a FAILED line
# naming the second argument, and status 1.
release_of() {
  helper "$RELEASE_TAGS" "$CLONE" "$1" || :
  if [[ "$HELPER_OUT" =~ ^RELEASE\ (v[0-9]+\.[0-9]+\.[0-9]+)$ ]]; then
    printf '%s\n' "${BASH_REMATCH[1]}"
  elif [ "$HELPER_OUT" != NO_RELEASE ]; then
    echo "FAILED cannot read the release tags reaching $2: $HELPER_REASON"
    return 1
  fi
}
# The release tags naming a commit, one a line in release order, or nothing when none does; when they cannot be read, a
# FAILED line naming the second argument, and status 1. An answer of no lines is one that cannot be read.
releases_naming() {
  local line names=
  helper "$RELEASE_TAGS" --naming "$CLONE" "$1" || :
  if [ "$HELPER_OUT" != NO_RELEASE ]; then
    while IFS= read -r line; do
      if ! [[ "$line" =~ ^RELEASE\ (v[0-9]+\.[0-9]+\.[0-9]+)$ ]]; then
        echo "FAILED cannot read the release tags naming $2: $HELPER_REASON"
        return 1
      fi
      names+="${BASH_REMATCH[1]}"$'\n'
    done <<<"$HELPER_OUT"
  fi
  printf '%s' "$names"
}
# The commits git log lists for a range, one a line; when git cannot list them, an UNLISTED line naming the range and
# git's error in their place, and status 1, so a failure never reads as a range holding no commits. Each end of a range
# is a full object id or a ref's full name known to exist, never a short id, which git resolves as a ref of that name
# first. The commits are git's stdout alone, so a warning on stderr is never listed as one, and --no-show-signature keeps
# the signature check log.showSignature would print out of each commit's line.
log_lines() {
  local listed code=0 reason
  listed=$(git -C "$CLONE" log --oneline --no-decorate --no-show-signature "$1" 2>"$GIT_ERRORS") || code=$?
  if [ "$code" -ne 0 ]; then
    reason=$(errors_line)
    echo "UNLISTED $1 ${reason:-git log exited $code and printed nothing}"
    return 1
  fi
  [ -z "$listed" ] || shown_lines "$listed"
}
# The short name of a commit given by its full object id, for display alone; when git cannot give it, a FAILED line
# naming the second argument, and status 1.
short_name() {
  local named code=0 reason
  named=$(git -C "$CLONE" rev-parse --short "$1" 2>"$GIT_ERRORS") || code=$?
  if [ "$code" -ne 0 ]; then
    reason=$(errors_line)
    echo "FAILED cannot read the short name of $2: ${reason:-git rev-parse exited $code and printed nothing}"
    return 1
  fi
  printf '%s\n' "$named" | tr -d '\r'
}
# Whether the release $2 raises the breaking component (the major, or the minor while the major is 0) above the
# release $1, or untagged: release_tags.py compares them, as the one reader of a version, which holds a number of any
# length exactly. Status 0 when it does, 1 when it does not, and 2 with a FAILED line when the two cannot be compared.
raises_breaking() {
  helper "$RELEASE_TAGS" --raises "$1" "$2" || :
  case "$HELPER_OUT" in
    RAISES) return 0 ;;
    WITHIN) return 1 ;;
  esac
  echo "FAILED cannot compare release $1 with $2: $HELPER_REASON"
  return 2
}

# Every ref below is named in full: Git resolves a short name as refs/tags/<name> before refs/heads/<name> or
# refs/remotes/<name>, so a tag named main or origin/main would stand in for the branch. A full name is exact only while
# the ref exists, as git's lookup rules go on to other refs when it does not, so each lookup whose answer is whether a
# ref exists goes through ref_object, and a ref is named to git in a revision only once it is known to exist. The
# switch to main and the switch back name a branch by its short name to switch, which takes a branch alone.
MAIN=refs/heads/main
ORIGIN_MAIN=refs/remotes/origin/main

# check runs main's deploy.py, never the one on a branch the clone was left on, such as another author's pull request
# checked out to look at it, which would otherwise run as the user before anything said the clone is not on main. Main
# is local main, or origin/main as the clone last fetched it when there is no local main yet, each looked up exactly.
# When the clone's HEAD holds main's tree, which the DIRTY stop above leaves its tracked files at, check runs in the
# clone, as the deployment below does; otherwise it runs from main's tree, which git archive writes to a temporary
# folder. A lookup git cannot answer is a FAILED line with git's reason, never a main the clone lacks.
FOUND=0
MAIN_SOURCE=$MAIN
ref_object "$MAIN" || FOUND=$?
if [ "$FOUND" -eq 1 ]; then
  FOUND=0
  MAIN_SOURCE=$ORIGIN_MAIN
  ref_object "$ORIGIN_MAIN" || FOUND=$?
fi
if [ "$FOUND" -eq 1 ]; then
  echo "FAILED cannot read the pin with main's deploy.py: the clone has neither $MAIN nor $ORIGIN_MAIN;" \
    "run 'git fetch origin refs/heads/main:refs/heads/main' in the clone, whose origin must be the repository it" \
    "was cloned from, then retry"
  exit 1
elif [ "$FOUND" -eq 2 ]; then
  echo "FAILED cannot look up $MAIN_SOURCE: $GIT_REASON"
  exit 1
fi
if ! git_quiet rev-parse --verify "$GIT_OUT^{tree}"; then
  echo "FAILED cannot read the tree of $MAIN_SOURCE: ${GIT_REASON:-git answered no}"
  exit 1
fi
MAIN_TREE=$GIT_OUT
require_deploy_py "$MAIN_TREE" "$MAIN_SOURCE"
if ! git_quiet rev-parse --verify "HEAD^{tree}"; then
  echo "FAILED cannot read the tree the clone is on: ${GIT_REASON:-git answered no}"
  exit 1
fi
# Run in the clone, check trusts its untracked and ignored files, as the deployment below does and .github/SECURITY.md
# states: Python imports a module beside deploy.py first, and switching branches removes another branch's tracked
# files, so only code the user ran can leave one there.
CHECK_TREE=$CLONE
if [ "$GIT_OUT" != "$MAIN_TREE" ]; then
  if ! MAIN_COPY=$(mktemp -d "$TEMPLATE" 2>&1); then
    echo "FAILED cannot create a temporary folder for main's tree: $(one_line "$MAIN_COPY")"
    MAIN_COPY=
    exit 1
  fi
  # The tree is named by its object, the one compared above, so a ref moved meanwhile cannot change what is written.
  # git archive writes it to a file in the folder, and tar extracts the file beside it: through a pipe, a tar that
  # stops reading at the archive's end marker, as macOS's does, leaves git writing its padding to a closed pipe, and
  # git dies of SIGPIPE without a word. tar reads the file on its standard input, as GNU tar, Git for Windows' own,
  # takes a -f path holding a drive letter's colon for a remote host's. A step that fails without a word is named with
  # its exit status.
  MAIN_ARCHIVE="$MAIN_COPY/main.tar"
  CHECK_TREE="$MAIN_COPY/tree"
  STEP=0
  OUTPUT=$(git -C "$CLONE" archive --format=tar -o "$MAIN_ARCHIVE" "$MAIN_TREE" 2>&1) || STEP=$?
  STEP_NAME="git archive"
  if [ "$STEP" -eq 0 ]; then
    STEP_NAME="tar"
    OUTPUT=$({ mkdir -- "$CHECK_TREE" && tar -x -f - -C "$CHECK_TREE" <"$MAIN_ARCHIVE"; } 2>&1) || STEP=$?
  fi
  if [ "$STEP" -ne 0 ]; then
    REASON=$(one_line "$OUTPUT")
    echo "FAILED cannot write main's tree out to read the pin with its deploy.py:" \
      "${REASON:-$STEP_NAME exited $STEP and printed nothing}"
    exit 1
  fi
fi

# check names the deployed commit as "<name> (<commit>)", the commit alone, or unknown, followed by the pin when the
# deployment was made with `deploy.py --at <ref>`. Its exit status alone does not stop the update: a check that reports
# a missing tool exits 1 and still names the commit. That line is the only word on whether the installation is pinned,
# so a check that prints none, or one the update cannot read, stops the update rather than deploy over a pin it could
# not see. DEPLOYED_COMMIT is the commit's full name, or empty when check names none, so it is never taken for an option.
PIN_MARK=", pinned with --at "
PIN_UNKNOWN="FAILED cannot read whether the installation is pinned:"
CHECK_CODE=0
CHECK_OUTPUT=$("$PYTHON" "$CHECK_TREE/deploy.py" check </dev/null 2>&1) || CHECK_CODE=$?
CHECK_OUTPUT=$(printf '%s' "$CHECK_OUTPUT" | tr -d '\r')
if [ -n "$MAIN_COPY" ]; then
  rm -rf -- "$MAIN_COPY"
  MAIN_COPY=
fi
DEPLOYED_LINE=$(grep -m 1 -e "^Deployed commit: " <<<"$CHECK_OUTPUT")
if [ -z "$DEPLOYED_LINE" ] && [ -z "$CHECK_OUTPUT" ]; then
  echo "$PIN_UNKNOWN deploy.py check exited $CHECK_CODE and printed nothing"
  exit 1
elif [ -z "$DEPLOYED_LINE" ]; then
  echo "$PIN_UNKNOWN deploy.py check exited $CHECK_CODE without naming the deployed commit:" \
    "$(one_line "$CHECK_OUTPUT" reason-end)"
  exit 1
fi
DEPLOYED=${DEPLOYED_LINE#Deployed commit: }
PIN_REF=
case "$DEPLOYED" in
  *"$PIN_MARK"*) PIN_REF=${DEPLOYED##*"$PIN_MARK"} && DEPLOYED=${DEPLOYED%"$PIN_MARK"*} ;;
esac
# A commit check or the deployer names as "<name> (<commit>)" is the commit inside the parentheses.
commit_named() {
  local named=$1
  case "$named" in
    *")") named=${named##*"("} && named=${named%")"} ;;
  esac
  printf '%s' "$named"
}
DEPLOYED=$(commit_named "$DEPLOYED")
# A commit that is neither a full name nor unknown, or a pin mark with no ref after it or a ref holding a space, which
# no ref the deployer records can, is a line the update cannot read.
DEPLOYED_COMMIT=
if [[ "$DEPLOYED" =~ ^([0-9a-f]{40}|[0-9a-f]{64})$ ]]; then
  DEPLOYED_COMMIT=$DEPLOYED
fi
if { [ -z "$DEPLOYED_COMMIT" ] && [ "$DEPLOYED" != unknown ]; } ||
  { [[ "$DEPLOYED_LINE" == *"$PIN_MARK"* ]] && ! [[ "$PIN_REF" =~ ^[^[:space:]]+$ ]]; }; then
  echo "$PIN_UNKNOWN deploy.py check printed: $(one_line "$DEPLOYED_LINE")"
  exit 1
fi

# The release channel pins the installation at the release it deploys, naming the tag in full, as refs/tags/<tag>, so
# its own pin is one whose ref is the full name of a release tag naming its commit: any of them, so a later release
# tagged on the pinned commit leaves the pin the update's own. Any other pin is the user's, such as one made by hand
# with `deploy.py --at <tag>` to step back from a regression, and stops the update until --unpin; the release channel
# moves its own pin to each later release, and the main channel replaces it.
OWN_PIN=
if [ -n "$PIN_REF" ] && [ -n "$DEPLOYED_COMMIT" ] && [ "${PIN_REF#refs/tags/}" != "$PIN_REF" ]; then
  PINNED_RELEASES=$(releases_naming "$DEPLOYED_COMMIT" "the pinned commit $DEPLOYED_COMMIT") ||
    { echo "$PINNED_RELEASES"; exit 1; }
  while IFS= read -r PINNED_RELEASE; do
    if [ -n "$PINNED_RELEASE" ] && [ "$PIN_REF" = "refs/tags/$PINNED_RELEASE" ]; then
      OWN_PIN=1
    fi
  done <<<"$PINNED_RELEASES"
fi
USER_PIN=
if [ -n "$PIN_REF" ] && [ -z "$OWN_PIN" ] && [ -z "$UNPIN" ]; then
  USER_PIN=1
fi

# On the main channel a user's pin would be replaced by main, so the update stops before the fetch. The release channel
# stops at a user's pin after the fetch, once it knows the release it would deploy. A pin check did not name, as when
# the manifest changed after it ran, does not stop the update here; on either channel the deployer itself refuses to
# replace a user's pin without --unpin, which ends the update with DEPLOY_PINNED below. So does a pin the user made
# over the update's own after check named it: the deployer decides whose the pin is under its lock.
if [ "$CHANNEL" = main ] && [ -n "$USER_PIN" ]; then
  echo "PINNED $(whole_name "$PIN_REF") $DEPLOYED"
  exit 1
fi

# The two calls to origin, the tag check here and the fetch below, run through remote_refs.py beside this script, which
# runs git through ejryan89-skill-core's GitClient: with no prompt, no askpass helper that an inherited GIT_ASKPASS,
# core.askPass, or SSH_ASKPASS names, no Git Credential Manager dialog, and a time limit, so a credential the helpers
# cannot give without asking, or a remote that never answers, ends the update with FETCH_FAILED and git's reason
# instead of holding it. Each IN_CLONE <tag> line before CHECKED or FETCHED names a tag the clone holds that shadows a
# branch, read there too, so the update has one rule for which tag shadows a branch. Its last line is CHECKED,
# FETCHED, or ORIGIN_FAILED <reason> for origin's failure, which alone is FETCH_FAILED; FAILED <reason>, a fault of the
# script, of a git that could not run, or of the clone itself, such as a ref git could not lock or tags it could not
# list, and any other last line end the update with FAILED naming remote_refs.py, never as a fetch origin refused.
REMOTE_REFS="$SCRIPTS/remote_refs.py"
REMOTE_OUT=
remote_refs() {
  local last
  helper "$REMOTE_REFS" "$@" || :
  last=${HELPER_OUT##*$'\n'}
  case "$last" in
    CHECKED | FETCHED)
      REMOTE_OUT=$HELPER_OUT
      return 0
      ;;
  esac
  case "$last" in
    "ORIGIN_FAILED "*) printf 'FETCH_FAILED\n%s\n' "${last#ORIGIN_FAILED }" ;;
    "FAILED "*) printf 'FAILED remote_refs.py %s failed: %s\n' "$1" "${last#FAILED }" ;;
    *) printf 'FAILED remote_refs.py %s printed no result: %s\n' "$1" "$HELPER_REASON" ;;
  esac
  return 1
}

# A tag named like a branch the update reads, in any case, on origin or in the clone, stops it before anything is
# fetched: such a tag still shadows the branch in the user's own Git commands. stop_shadowed stops the update with
# each tag remote_refs.py named, origin's first.
stop_shadowed() {
  local shadows
  shadows=$(printf '%s\n' "$REMOTE_OUT" |
    awk '$1 == "ON_ORIGIN" { print $2 " on origin" } $1 == "IN_CLONE" { print $2 " in the clone" }')
  if [ -n "$shadows" ]; then
    echo "TAG_SHADOWS_BRANCH"
    printf '%s\n' "$shadows"
    exit 1
  fi
}
remote_refs shadows "$CLONE" || exit 1
stop_shadowed

# Release tags are fetched too, so both sides' versions can be compared below and the release channel finds its
# release. The negative refspecs keep the tag fetch from creating a shadowing tag that origin published after the
# check above, by its exact name alone, so a tag in another case the fetch brought stops the update here. remote_refs.py
# names the same refs as MAIN and ORIGIN_MAIN above.
remote_refs fetch "$CLONE" || exit 1
stop_shadowed

# origin/main as the fetch left it, looked up exactly before anything names it in a revision: AFTER_COMMIT, the full
# object id main is fast-forwarded to and every list of the pulled commits ends at, so a ref named like a short id never
# stands in for it. A fetch that left no such ref, or a lookup git cannot answer, stops the update.
FOUND=0
ref_object "$ORIGIN_MAIN" || FOUND=$?
if [ "$FOUND" -eq 1 ]; then
  echo "FAILED cannot look up $ORIGIN_MAIN: the clone has no such ref"
  exit 1
elif [ "$FOUND" -eq 2 ]; then
  echo "FAILED cannot look up $ORIGIN_MAIN: $GIT_REASON"
  exit 1
fi
AFTER_COMMIT=$GIT_OUT

# The highest release on origin/main: the release the release channel deploys, and the one the stop below compares on
# either channel. RELEASE_REF is that tag's full name and RELEASE_COMMIT its commit; DEPLOY_END is the commit the
# update would deploy, which the stop's commit list ends at.
TARGET=$(release_of "$ORIGIN_MAIN" origin/main) || { echo "$TARGET"; exit 1; }
DEPLOY_END=$ORIGIN_MAIN
if [ "$CHANNEL" = release ]; then
  if [ -z "$TARGET" ]; then
    echo "NO_RELEASE"
    exit 1
  fi
  RELEASE_REF="refs/tags/$TARGET"
  # Without --quiet, which silences --verify's error, git names why the tag cannot be read.
  if ! git_quiet rev-parse --verify "$RELEASE_REF^{commit}"; then
    echo "FAILED cannot read the commit of $RELEASE_REF: ${GIT_REASON:-git answered no}"
    exit 1
  fi
  RELEASE_COMMIT=$GIT_OUT
  DEPLOY_END=$RELEASE_REF
  # A user's pin at the release's own commit is the deployment the update would make, so it does not stop it; the
  # deployer keeps the pin's ref as the user wrote it, so the next release stops here again.
  if [ -n "$USER_PIN" ] && [ "$DEPLOYED_COMMIT" != "$RELEASE_COMMIT" ]; then
    echo "PINNED $(whole_name "$PIN_REF") $DEPLOYED"
    exit 1
  fi
fi

# The deployed commit as the fetched clone holds it: KNOWN_COMMIT is DEPLOYED_COMMIT when the clone holds it as a
# commit, and empty when check names none or the clone does not hold it, as when it was on a branch since deleted and
# pruned. git's --verify --quiet answers 1 with nothing printed only for a name it cannot find; any other failure is a
# FAILED line, so a git that cannot answer is never read as a commit the clone lacks.
KNOWN_COMMIT=
NOT_IN_CLONE=
if [ -n "$DEPLOYED_COMMIT" ]; then
  VERIFIED=0
  git_quiet rev-parse --verify --quiet "$DEPLOYED_COMMIT^{commit}" || VERIFIED=$?
  if [ "$VERIFIED" -eq 0 ]; then
    KNOWN_COMMIT=$DEPLOYED_COMMIT
  elif [ "$VERIFIED" -eq 1 ]; then
    NOT_IN_CLONE="NOT_IN_CLONE $DEPLOYED_COMMIT"
  else
    echo "FAILED cannot look up the deployed commit $DEPLOYED_COMMIT: $GIT_REASON"
    exit 1
  fi
fi

# Why a list of commits that starts from local main, for want of a deployed commit the clone holds, is not listed in a
# clone with no local main: there is no commit to start it from, which an empty list would hide.
NO_LIST_BASE="not listed: check names no deployed commit the clone holds, and the clone has no local main"

# The installed version is the release of the deployed commit, not of local main, which a pull by hand may have moved
# past it. Without a release on origin/main there is nothing to cross. A deployed commit no release tag reaches counts
# as version zero, and one check does not name, or the clone does not hold, stops at any release.
CROSSED=
if [ -n "$TARGET" ]; then
  CURRENT=unknown
  if [ -n "$KNOWN_COMMIT" ]; then
    CURRENT=$(release_of "$KNOWN_COMMIT" "the deployed commit $KNOWN_COMMIT") || { echo "$CURRENT"; exit 1; }
  fi
fi
if [ -n "$TARGET" ] && [ "$CURRENT" != "$TARGET" ]; then
  RAISED=1
  if [ "$CURRENT" != unknown ]; then
    CURRENT=${CURRENT:-untagged}
    COMPARED=0
    ANSWER=$(raises_breaking "$CURRENT" "$TARGET") || COMPARED=$?
    if [ "$COMPARED" -eq 1 ]; then
      RAISED=
    elif [ "$COMPARED" -ne 0 ]; then
      echo "$ANSWER"
      exit 1
    fi
  fi
  if [ -n "$RAISED" ]; then
    if [ -z "$CROSS_MAJOR" ]; then
      echo "MAJOR_UPDATE $CURRENT..$TARGET"
      [ -z "$NOT_IN_CLONE" ] || echo "$NOT_IN_CLONE"
      # The commits the update would deploy: from the deployed commit, or from local main when check names none or
      # the clone does not hold it. A clone with no local main yet, which the exact lookup's quiet exit 1 alone says,
      # has none to list from, and any other answer of the lookup is git's reason; either is an UNLISTED line, never an
      # empty list. The deployed commit, an object's full name, is one the lookup above found the clone holds, and main
      # is looked up exactly.
      LISTED_FROM=${KNOWN_COMMIT:-$MAIN}
      VERIFIED=0
      if [ -z "$KNOWN_COMMIT" ]; then
        ref_object "$MAIN" || VERIFIED=$?
      fi
      if [ "$VERIFIED" -eq 0 ]; then
        log_lines "$LISTED_FROM..$DEPLOY_END"
      elif [ "$VERIFIED" -eq 1 ]; then
        echo "UNLISTED $LISTED_FROM..$DEPLOY_END $NO_LIST_BASE"
      else
        echo "UNLISTED $LISTED_FROM..$DEPLOY_END $GIT_REASON"
      fi
      exit 1
    fi
    CROSSED="$CURRENT..$TARGET"
  fi
fi

# A diverged main stops before the switch to main, so the clone stays on the branch it was found on. A clone with no
# local main yet, which the exact lookup's quiet no alone says, leaves the decision to the switch, which creates main
# at origin/main, and to the fast-forward below; a lookup or a comparison git cannot answer is a FAILED line with git's
# reason, never a diverged main.
HAS_MAIN=0
MAIN_COMMIT=
ref_object "$MAIN" || HAS_MAIN=$?
if [ "$HAS_MAIN" -eq 2 ]; then
  echo "FAILED cannot look up $MAIN: $GIT_REASON"
  exit 1
elif [ "$HAS_MAIN" -eq 0 ]; then
  MAIN_COMMIT=$GIT_OUT
  ANCESTOR=0
  git_quiet merge-base --is-ancestor "$MAIN" "$ORIGIN_MAIN" || ANCESTOR=$?
  if [ "$ANCESTOR" -eq 1 ]; then
    echo "NOT_FAST_FORWARD"
    log_lines "$ORIGIN_MAIN..$MAIN"
    exit 1
  elif [ "$ANCESTOR" -eq 2 ]; then
    echo "FAILED cannot tell whether $MAIN is an ancestor of $ORIGIN_MAIN: $GIT_REASON"
    exit 1
  fi
fi

# The branch or, when HEAD is detached, the commit the clone was found on, to return to if the fast-forward fails.
# symbolic-ref --quiet says HEAD is detached only by its quiet no; any other failure of it, or of the commit lookup,
# which runs without --quiet so git names why it cannot resolve HEAD, leaves nothing to return to, so the update stops
# before it switches branches, with git's reason. An answer naming nothing is refused too. The branch is read by its
# full name, never --short, which names it heads/<branch> when a tag shares its name, a revision that checkout would
# leave HEAD detached at.
SYMBOLIC=0
git_quiet symbolic-ref --quiet HEAD || SYMBOLIC=$?
if [ "$SYMBOLIC" -eq 2 ]; then
  echo "FAILED cannot read the branch the clone is on: $GIT_REASON"
  exit 1
elif [ "$SYMBOLIC" -eq 1 ] && ! git_quiet rev-parse --verify HEAD; then
  echo "FAILED cannot read the commit the clone is on: ${GIT_REASON:-git answered no}"
  exit 1
fi
FOUND_ON=$GIT_OUT
if [ -z "$FOUND_ON" ]; then
  echo "FAILED cannot read the branch or the commit the clone is on: git named none"
  exit 1
fi
# The deployment below runs deploy.py as the fast-forward leaves it, origin/main's as fetched, which need not be the
# tree check ran from, so it is required there too, before the switch to main changes the clone.
require_deploy_py "$AFTER_COMMIT" "$ORIGIN_MAIN"
# Main's commit before the fast-forward is a full object id too: local main's, or origin/main's when the clone has no
# local main yet, which the switch below then creates there.
BEFORE_COMMIT=${MAIN_COMMIT:-$AFTER_COMMIT}
# Every short name the report prints is read before the switch to main, so a FAILED line never follows a change to the
# clone; the deployed commit is known already.
AFTER=$(short_name "$AFTER_COMMIT" "main after the fast-forward") || { echo "$AFTER"; exit 1; }
BEFORE=$AFTER
if [ "$BEFORE_COMMIT" != "$AFTER_COMMIT" ]; then
  BEFORE=$(short_name "$BEFORE_COMMIT" "main before the fast-forward") || { echo "$BEFORE"; exit 1; }
fi
OLD=
if [ -n "$KNOWN_COMMIT" ]; then
  OLD=$(short_name "$KNOWN_COMMIT" "the deployed commit $KNOWN_COMMIT") || { echo "$OLD"; exit 1; }
fi
# Main is switched to with switch, which takes a branch alone, so with no local main a ref such as
# refs/remotes/main/HEAD, which checkout would resolve main through, never leaves HEAD detached. With no local main,
# which the exact lookup above found, main is created at origin/main, named in full now that it is known to exist, and
# tracking it, as checkout's guess would have made it. Each switch and the merge take --no-overwrite-ignore: git replaces
# an ignored file by default, and the DIRTY stop above names none.
if [ "$HAS_MAIN" -eq 0 ]; then
  OUTPUT=$(git -C "$CLONE" switch --quiet --no-overwrite-ignore main 2>&1)
else
  OUTPUT=$(git -C "$CLONE" switch --quiet --no-overwrite-ignore --create main --track "$ORIGIN_MAIN" 2>&1)
fi || {
  echo "CHECKOUT_FAILED"
  shown_lines "$OUTPUT"
  exit 1
}
# A branch is switched back to with switch, which takes a branch alone, so a tag of the same name cannot be picked; a
# detached HEAD is returned to its commit. Git's error is printed only when a step fails, as the step's reason.
if ! OUTPUT=$(git -C "$CLONE" merge --ff-only --quiet --no-overwrite-ignore "$AFTER_COMMIT" 2>&1); then
  echo "NOT_FAST_FORWARD"
  shown_lines "$OUTPUT"
  FOUND_BRANCH=${FOUND_ON#refs/heads/}
  if [ "$FOUND_ON" != "$MAIN" ]; then
    if [ "$FOUND_BRANCH" != "$FOUND_ON" ]; then
      OUTPUT=$(git -C "$CLONE" switch --quiet --no-overwrite-ignore "$FOUND_BRANCH" 2>&1)
    else
      OUTPUT=$(git -C "$CLONE" switch --quiet --no-overwrite-ignore --detach "$FOUND_ON" 2>&1)
    fi || echo "still on main: cannot switch back to $(whole_name "$FOUND_BRANCH"): $(one_line "$OUTPUT")"
  fi
  exit 1
fi

# The main channel reports how local main moved. The release channel reports how the installation moves, from the
# deployed commit to the release: the commits the release adds, and those the deployment had that the release does
# not carry, as when the installation followed main past the release.
if [ "$CHANNEL" = main ]; then
  if [ "$BEFORE_COMMIT" = "$AFTER_COMMIT" ]; then
    echo "UP_TO_DATE $AFTER"
  else
    echo "UPDATED $BEFORE..$AFTER"
    log_lines "$BEFORE_COMMIT..$AFTER_COMMIT"
  fi
elif [ "$DEPLOYED_COMMIT" = "$RELEASE_COMMIT" ]; then
  echo "UP_TO_DATE $TARGET"
elif [ -z "$KNOWN_COMMIT" ]; then
  # Without a deployed commit the clone holds, the commits listed are those the release adds to local main as it was
  # before the fast-forward, as the stop listed them, and what the release drops from the deployed commit is not
  # claimed either way. A clone that had no local main has no such commits to list, so an UNLISTED line says so.
  echo "UPDATED unknown..$TARGET"
  [ -z "$NOT_IN_CLONE" ] || echo "$NOT_IN_CLONE"
  if [ "$HAS_MAIN" -eq 0 ]; then
    log_lines "$BEFORE_COMMIT..$RELEASE_REF"
  else
    echo "UNLISTED $MAIN..$RELEASE_REF $NO_LIST_BASE"
  fi
else
  echo "UPDATED $OLD..$TARGET"
  log_lines "$KNOWN_COMMIT..$RELEASE_REF"
  if LEFT=$(log_lines "$RELEASE_REF..$KNOWN_COMMIT"); then
    if [ -n "$LEFT" ]; then
      echo "NOT_IN_RELEASE $TARGET..$OLD"
      printf '%s\n' "$LEFT"
    fi
  else
    printf '%s\n' "$LEFT"
  fi
fi
if [ -n "$CROSSED" ]; then
  echo "CROSSED $CROSSED"
fi

# A fresh process runs the deployer exactly as it now is on main. On the release channel it deploys the release's tree
# with --at, which moves the release channel's own pin and refuses to replace any other without --unpin. On the main
# channel it refuses to replace any pin without --unpin, and, when check named the release channel's own pin, it is
# given --unpin-release, which replaces that pin only while the manifest it reads under its lock still records it, so
# a pin the user made since is refused. --unpin is given when the user passed it, and a pin check did not name, or
# one made since check ran, stops there: the deployer exits 1 with the line below, which names the ref the deployment
# was pinned with and its commit as check does, and which the deployer's tests hold.
DEPLOY_OPTIONS=(--all)
if [ "$CHANNEL" = release ]; then
  DEPLOY_OPTIONS+=(--at "$RELEASE_REF")
fi
if [ -n "$UNPIN" ]; then
  DEPLOY_OPTIONS+=(--unpin)
elif [ "$CHANNEL" = main ] && [ -n "$OWN_PIN" ]; then
  DEPLOY_OPTIONS+=(--unpin-release)
fi
"$PYTHON" "$CLONE/deploy.py" "${DEPLOY_OPTIONS[@]}" </dev/null 2>"$DEPLOY_ERRORS"
CODE=$?
cat -- "$DEPLOY_ERRORS" >&2
PIN_REFUSAL="ERROR: Refusing to replace the deployment pinned with --at "
PIN_REFUSAL_END=" without --unpin."
if [ "$CODE" -eq 1 ]; then
  REFUSED=$(tr -d '\r' <"$DEPLOY_ERRORS" | grep -m 1 -F -e "$PIN_REFUSAL")
  case "$REFUSED" in
    "$PIN_REFUSAL"*" to "*"$PIN_REFUSAL_END")
      # A ref holds no space, so the first " to " ends it.
      REFUSED=${REFUSED#"$PIN_REFUSAL"} && REFUSED=${REFUSED%"$PIN_REFUSAL_END"}
      echo "DEPLOY_PINNED $(whole_name "${REFUSED%% to *}") $(whole_name "$(commit_named "${REFUSED#* to }")")"
      exit 1
      ;;
  esac
fi
if [ "$CODE" -ne 0 ]; then
  echo "DEPLOY_FAILED $CODE"
  exit 1
fi
echo "DEPLOYED"
