# cross-file-break

One defect that two reviewers can each report in a file of their own. The procedure renames the result column
`item_name` to `item_title`, which the older release still running beside this one reads, and a line the change edits in
`LoanStore.cs` still reads the old name. Giving the column its old name back resolves both.

The review records two findings: the upgrade reviewer's at the procedure and the service reviewer's at the reader. They
stay two, since findings merge only at one place and this manifest has no reviewer cite code outside its own finding's
line ("Finding ledger" in `docs/code-review-operations.md`).
