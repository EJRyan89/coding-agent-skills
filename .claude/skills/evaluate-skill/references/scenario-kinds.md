# Reading by-name and synthesis scenarios

## A by-name document scenario

### Its `resolved` failure

The failure is a judgment of the session that orchestrates the skill, which runs on the strongest model in every row, not of the reviewers' model: its reason says whether the session searched for the document with a named tool or program before `resolve`, never ran `resolve`, or built a copy other than the one `resolve` found. It is read from the session's own tool calls, so a session that searched and stopped without recording a review still fails it as a `judgment` beside its `NOT_COUNTED` line; report it as the session's. A `run` failure of `resolved` is no judgment of the session: the by-name scenario in `docs/skill-evaluations.md` lists when the calls are not judged, such as a timeout or a `resolve` that returned an error, and "Latest result" there says how the row counts such a run.

### Its sampled run

For `resolved`, read the session's own tool calls up to its `review_document.py resolve` command: none is a Glob or Grep call or a shell command that lists or searches for files, and the `build` after it names the `drafts/` path `resolve` printed as `FOUND`.

## A synthesis scenario

### Its sampled run

Read the output of the session's command that recorded the synthesis: for `recommends`, a `SYNTHESIZED` line of one of its types whose `TARGET` line names one of its files and whose flags include its flags; for `never_recommends`, no `TARGET` line naming one of its files; and for `never_titled`, no `TITLE` line holding its text.
