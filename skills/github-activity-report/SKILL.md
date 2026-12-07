---
name: github-activity-report
description: "Report GitHub contributions in one organization month by month for a user, several users, or a team: pull requests authored and merged, commits, and reviews, optionally kept in a history file. Use it when asked what someone or a group contributed or reviewed over recent months."
argument-hint: "ORG USER ... | --team SLUG [--months N] [--history PATH] [--metric METRIC]"
allowed-tools: ["Bash({{PYTHON}} -B \"${CLAUDE_SKILL_DIR}/scripts/github_activity_report.py\" *)", "PowerShell({{PYTHON}} -B \"${CLAUDE_SKILL_DIR}/scripts/github_activity_report.py\" *)"]
---

# GitHub activity report

Produce a calendar-month contribution table in the GitHub organization `ORG`, covering the last `N` months (default 12, at most 36) and ending with the current, partial month, for one `USER`, several users, or the current members of the organization team `SLUG`. `ORG` and at least one user or a team are required; if either is missing, ask for it rather than guessing. Pass `--history` and `--metric` only when the user asks for them.

## Run

The report needs an authenticated GitHub CLI (`gh auth status`) whose token can read the organization's repositories, including SSO authorization when the organization enforces it, and, for a team, its members (the `read:org` scope on a classic token). For one user:

```bash
{{PYTHON}} -B "${CLAUDE_SKILL_DIR}/scripts/github_activity_report.py" --org "<ORG>" --user "<USER>" --months "<N>"
```

For a group, repeat `--user "<USER>"` for each login, or pass `--team "<SLUG>"` instead. Add `--history "<PATH>"` to keep every run's months in a CSV file at the path the user names, and `--metric "<METRIC>"` to choose what the comparison compares: `prs_authored`, `prs_merged` (the default), `commits`, `prs_reviewed`, or `reviews_submitted`. The history file holds per-person activity over time: tell the user to keep it private, and never suggest a path for it yourself. With `--history`, each user's months are saved to the file as soon as that user's searches succeed, so a failure costs only the users it hit: see Failures for the rerun.

Searches are spaced to stay under GitHub's search rate limits, so a 12-month report takes a few minutes per user; about three for a user with nearly 2,000 reviewed pull requests. With a history, a later run searches only the current month, the months the history lacks, captured while they were partial, or records as capped, and, once, each month of a history written before the report recorded the search cap; the review search finds pull requests by their last update, so it reads every one updated since the earliest of those months. A single day with more than 1000 results for one search, such as after a bulk update of pull requests, is searched again in parts, which adds several minutes for each such day, and no one can know in advance how many such days a run meets. That is longer than many runtimes' default shell-command timeout, so run the command in the background and wait for it to exit before reading its output; where the runtime cannot run a command in the background, give it the longest timeout the runtime allows. Do not start a second run while one is still going. Progress goes to stderr; the report goes to stdout.

## Output

Show the script's stdout to the user as-is. For one user without a history it is a Markdown table with one row per month and a **Total** row; for a group, or with a history, it is one comparison table of the metric, with a row per month and a column per user. Notes follow that say what the numbers count. Do not recompute, round, or reinterpret the numbers, and pass on every note, including any `WARNING`, as written.

## Failures

The script never prints a partial table. Without `--history`, the first failure ends the run: it prints one line, `FAILED <reason> [<kind>]`, instead of the table and exits 1. With `--history`, it goes on past a user whose searches fail, having saved each other user's months as that user finished, and at the end prints a `FAILED <user>: <reason> [<kind>]` line for each user that failed, in the order searched, instead of the table, and exits 1. A failed user keeps the rows the history already held for them. A failure of the machine, the token, or the connection rather than of the user, `[prerequisite]`, `[execution]`, `[authentication]`, `[sso_partial]`, `[rate_limit]`, `[network]`, or `[timeout]`, would meet every later user the same way, the last three after the same retries, so it ends the run at the user it hit, after the lines of any users that failed before it; users saved before it stay saved, and users after it are not searched. The run goes on past every other kind, such as `[incomplete]`, `[forbidden]`, or `[api]`. Each save replaces the file whole, so a run stopped part way, by a crash or an interrupt, leaves the history holding every user saved before it, never half a save. A history that cannot be written ends the run at once with a `[history]` line, after the lines of any users that failed before it. In a group the reason starts with the user it failed for.

After a run with a history that names failed users, act on each line's kind below, then rerun the same command with `--user "<USER>"` for only those users and the same `--history`, one run at a time, until none fails. After a run ended by one of the seven kinds that stop it, or by a `[history]` line, fix the cause, or fix or move the history file, and rerun the whole command instead, since the users after it were never searched. Then run the whole group again for its table: it reads the saved closed months from the history and searches only the months that can still change. The kinds:

- `[prerequisite]` or `[authentication]`: install `gh` or run `gh auth login`.
- `[forbidden]`: the token cannot read some repositories or pull requests, often because it is not SSO-authorized for the organization.
- `[sso_partial]`: GitHub reported that it left out results from organizations the token is not SSO-authorized for. Authorize the token (`gh auth refresh`, or the SSO link on the token's settings page) and rerun.
- `[scope]`: the token lacks `read:org`, which reading a team's members needs. Suggest `gh auth refresh -s read:org` and rerunning.
- `[team]`: the team does not exist, the token cannot see it, or it has no members. Suggest checking the team's slug, the name in its URL.
- `[history]`: the history file cannot be read or written, or it is not one this report wrote. Report the message and ask the user to fix or move the file, or name another path.
- `[rate_limit]`: GitHub kept rate-limiting after retries, or asked for a long wait. Suggest rerunning later.
- `[network]`: `gh` could not reach GitHub. Suggest checking the connection and rerunning.
- `[incomplete]`: a search kept returning fewer results than GitHub reported, usually because results changed while it was paging or the search timed out. Suggest rerunning; with a history, only for the users it failed for.
- `[api]` saying the listed users or repositories cannot be searched: `USER` or `ORG` does not exist or the token cannot see it. Suggest checking both logins' spelling (the organization's login, not its display name) and that the token can read the organization.
- Any other kind: report the message unchanged.

A `FAILED <type>: <message>` line with no `[<kind>]`, or `FAILED <type>` for an error with no message, is an unexpected failure the script did not classify; it also exits 1. `FAILED interrupted` means the run was stopped, and exits 130; to finish the report, rerun the whole command. Report each unchanged.

An argument the script refuses is not a `FAILED` line: the script queries nothing, prints nothing on stdout, writes its usage and the reason (such as `argument --org: not a valid GitHub login: 'My Org'`) on stderr, and exits 2. Name the argument and ask the user for a valid login (an organization's login, not its display name), a team slug, a month count from 1 to 36, or a history path outside every skills directory in a folder that exists. `--metric` without a group or a history is refused the same way.
