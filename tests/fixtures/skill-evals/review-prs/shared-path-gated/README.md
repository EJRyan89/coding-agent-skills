# shared-path-gated

The change of `shared-path-ungated` with its gate: `CanCancel`, which every deployment runs, holds a large order only
where `WholesaleHolds` is on. The reviewer is given the same lead, and should raise nothing about it.

The scenario allows a SUGGESTION, since a reviewer may fairly make one that is not about the gate: where holds are on,
`ExpireUnpaid` asks `CanCancel` too, so it no longer cancels a large unpaid order. The finding `shared-path-ungated`
expects, a MUST_FIX that asks for changes, fails both expectations here.

Limit: no expectation kind reads what a SUGGESTION is about, so one that wrongly calls the change ungated passes.
