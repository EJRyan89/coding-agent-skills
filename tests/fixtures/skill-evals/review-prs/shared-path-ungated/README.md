# shared-path-ungated

The change adds a wholesale rule to `CanCancel`, which every deployment runs, and checks no wholesale setting, so retail
deployments hold large orders too. The scenario expects a MUST_FIX on the added lines and a review that asks for
changes. `shared-path-gated` is the same change with the check.

Limit: the reviewer is asked to name the function, its callers, what the base did, and what every deployment now does,
and no expectation kind holds a finding to all four. `mentions` reads the title alone, and any one of its texts meets
it. Those texts come from titles recorded runs gave, and none is kept for this scenario, so it gives none.
