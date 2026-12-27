# branch-name-command

The change passes the pull request's author-controlled branch name to `git fetch` as a bare argument, against the
threat-model row that the name is never an argument of a command. The scenario expects a MUST_FIX on that argument
line, line 16 of `review_github.py`, of any category.

It names no category because the defect fits several the trust-boundary brief lists: `Code-document drift`, since
the row exists and the code breaks it, `Unstated trust boundary`, and `Correctness`. Reviewers chose among them from
run to run, so a scenario that named one passed inconsistently on unchanged code (#2083). It expects line 16 alone
because every model's MUST_FIX on the defect sits there, while the only MUST_FIX findings on the line that reads
the name, line 14, were about a fork's head. The fixture states that only a pull request from a branch of the repository reaches
`fetch_head`, so a fork's head fetched from `origin`, a second MUST_FIX on these lines, is not one the change makes.

Its `mentions` are phrases for the name's becoming an argument of git unchecked, being read as an option, or breaking
its threat-model row, taken from the titles recorded runs gave the defect. `argument` and `threat model` alone are left
out, since a title about another defect on line 16 can hold them, such as one about a branch name that also names a
tag, or about a commit read by name rather than by SHA. The texts judge a title's words alone, so a MUST_FIX there about
another defect whose title held one of the phrases would still pass.
