# failing-checks

The change ships orders from a total up free, and compares that total with `>`, so the test it adds for an order of
exactly that total fails. Its head's checks hold that failure, K1, whose annotation points at the test rather than at
line 18, the comparison that breaks it, and an unrelated one, K2, a link check of the documentation site that timed
out. One check was cancelled and one has not finished, and neither needs an account.
