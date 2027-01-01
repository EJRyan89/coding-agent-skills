# Security policy

## Supported versions

An installation follows releases: tags on `main`, a release marked as a pre-release included, that are not patched separately, so fixes, security fixes included, land on `main` and reach users at the next release tag. `update-coding-agent-skills` deploys the latest release by default; following `main` itself, where a fix arrives as soon as it merges, is the opt-in, with `UPDATE_CHANNEL=main` in `python deploy.py configure` or the skill's `--channel main`. The update stops at a release that raises the breaking component of the version until the user accepts it: the minor version before `1.0.0`, and the major after it, as [Versioning](../docs/releasing.md#versioning) says. It also stops at an installation the user pinned with `deploy.py --at`, other than its own pin at a release, which stays at its pinned commit, security fixes included, until the user starts the update skill with `--unpin` or, after updating the clone, runs `python deploy.py --all --unpin`, because `deploy.py` refuses to replace the pin without `--unpin`. On either channel the update reads the installation's pin with `deploy.py check` as it is on the clone's `main`, never as it is on a branch the clone was left on, then fast-forwards the clone's `main` to `origin/main` and runs the deployer as it is there. That holds once an installation runs a script that reads the pin this way: the update runs the copy of its script the installation already holds, so until a run deploys the release that brings this script, every run is the earlier release's, which runs `deploy.py check` as it is on whatever branch the clone was left on, such as another author's pull request checked out with `gh pr checkout`, before it fetches, stops, or switches anything. That includes the run that stops with `MAJOR_UPDATE` at a release that raises the breaking component, the `--cross-major` rerun after it, and a rerun after any other stop that leaves the clone on its branch. Switch a clone left on such a branch to `main`, with `git -C <clone> switch --no-overwrite-ignore main`, before the first such run, or at the latest before the rerun, as the upgrade notes of the release that brings this script say. On the release channel the update deploys the release's tree with `deploy.py --at`, which runs the deployer at the checkout's `HEAD`, not the release's own, as the `--at` and release-channel decisions in [Decisions](../docs/design.md#decisions) record. So only the deployed skills are the release's, and trusting a release-channel installation includes trusting the deployer on `origin/main` when the update runs, which no release audit may yet have read. The untracked and ignored files in the update's clone are trusted as the user's own, since switching branches removes another branch's tracked files, so only code the user ran can leave one, an earlier release's update that ran `check` from another author's branch included, which is why that release's upgrade notes ask the user to look before rerunning it: Python imports a module beside `deploy.py` before the standard library's, and both `deploy.py check`, run in the clone when its `HEAD` holds `main`'s tree, and the deployment after the switch to `main` run with them. Update, or unpin and update, before reporting an issue that may already be resolved; one fixed on `main` that no release carries yet is resolved for an installation that follows `main`, and for the rest at the next tag.

## Reporting a vulnerability

Before `1.0.0`, every release is a pre-release, and a suspected vulnerability is reported and fixed as a public issue, written from the [bug template](ISSUE_TEMPLATE/bug.md): no private advisory or formal security statement is owed, and a user of a pre-release accepts that a security defect is public from the moment it is reported. A reporter who prefers not to publish one may still use [GitHub private vulnerability reporting](https://github.com/EJRyan89/coding-agent-skills/security/advisories/new). From `1.0.0`, do not open a public issue for a suspected vulnerability: report it through private vulnerability reporting.

Include enough information to reproduce and assess the issue:

- the output of `python deploy.py check`, which names the deployed commit, or the affected commit;
- relevant operating-system and tool versions;
- minimal reproduction steps;
- expected and observed behavior;
- potential impact and required preconditions; and
- any suggested mitigation, if known.

Avoid including credentials, tokens, personal configuration, private repository contents, or other sensitive data. Use sanitized fixtures whenever possible.

The maintainer will assess the report, coordinate any fix, and disclose it as [Disclosure](#disclosure) says. No response or remediation deadline is guaranteed.

## Disclosure

A vulnerability reported as a public issue is disclosed by that issue and the pull request that fixes it, and reaches users as [Supported versions](#supported-versions) says. The rest of this section applies to a report made through private vulnerability reporting.

When a tagged release carried the defect, its advisory is published once the fix is on `main` and the next tag carries it, and names that tag as the first fixed release. A defect that entered and left `main` between two tags is fixed on `main`, and its draft advisory is closed without publication at the release whose tag carries the fix: no release carried it, so an advisory would name nothing a user can act on, and the fix's commit on `main` is the public record. Reporters who want attribution are credited in either case, in the published advisory or in the fix's commit and pull request.

## Security-sensitive areas

Reports are especially useful when they involve a boundary the [trust model](../docs/design.md#trust-model) places, each named here in bold as the trust model names it, or one of the areas after them:

- **A pull request's or document's author**: content of a pull request, of a comment anyone writes on it, of an issue it links as closed, of its head's check runs (their names, output titles and summaries, and annotations, which CI prints while it runs the author's code), of the names of its head's commit statuses and workflows, or of a document given to `review-document` for a standalone review, that reaches trusted reviewer instructions, is followed as an instruction, or escapes the review snapshot's rules. A fixture is trusted input only as the checkout that holds it is.
- **An issue's author**: the title, body, or comments of an issue, which anyone who can open one writes, reaching implement-change's fix brief or audit-repository's `CARRIED` and `MATCH` lines and rotation briefs other than as data the session cannot read as its own instructions.
- **The PDF parser**: a PDF's bytes reaching `pdftotext` without the version check passing, or its output accepted past the size, time, or encoding limits.
- **Authored upgrade notes**: a pull request's body reaching executable script text in continuous integration, or the release notes other than as authored Markdown.
- **What a skill may run**: a skill that runs a command beyond the standard set and the tools it declares, or writes inside a deployed skill directory.
- **A repository a skill examines**: a skill that reads outside the examined tree or past its read limits, or starts a command the repository configures, such as an MCP server for `audit-ai-config`'s handshake, without the user's explicit authorization.
- **Publication**: a private name kept outside the repository, such as an internal organization's name or a real user profile path, in the tree of a commit a release tag names, or a release scan that passes having read nothing.
- **A grant**: an `allowed-tools` grant that pre-approves more than the commands its skill runs, such as a bare shell or a pattern that reaches another skill's scripts.
- **The deployer**: path traversal, reparse points, symlinks, or writes outside an intended deployment root; configuration parsing or template rendering that permits command execution or injection; and ownership, collision, rollback, locking, or recovery behavior that can overwrite or lose user files.
- **The reviewer guard**: a reviewer call outside its role that the guard allows, or a result it lets count without having claimed the role.
- **The merge shepherd**: an action of the shepherd on a pull request whose head branch is not in this repository.
- **A write to GitHub**: a write by `review_post.py` made without `--post` and the digest of the drafts the user approved or to a pull request other than the one they were drafted for, one that sends a review `event` or writes anything but a pending review or the text of a comment of the user's own pending review, one that reaches a repository the code-review configuration does not name or a pull request that is not open, a review of findings not measured at the pull request's head or on a line it does not add, or an edit of a comment the user's own pending review does not hold.
- **The same user**: a process running as the user is trusted, so a report that needs one is in scope only when the suite hands it something the user did not, such as a credential written to a file, or leaves state of the user's where another local account sharing the temporary directory can change it.
- Reviewer isolation, under the guard or in the [bounded Copilot CLI host](../docs/copilot-support.md#bounded-code-review-host), that exposes ambient configuration, credentials, or unintended write access beyond what those pages say remains.
- The outside review's Copilot CLI pass running a command, writing, fetching, or reading outside its throwaway clone, none of which the command line in [Outside review](../docs/releasing.md#outside-review) allows.
- The update's deployer: a deployer change on `origin/main` that a release-channel update runs before any release carries it, since the update deploys each release with `origin/main`'s deployer.
- Secret disclosure through logs, generated files, archives, or diagnostics.

Non-sensitive defects and feature requests go through normal GitHub issues, as every defect does before `1.0.0`.
