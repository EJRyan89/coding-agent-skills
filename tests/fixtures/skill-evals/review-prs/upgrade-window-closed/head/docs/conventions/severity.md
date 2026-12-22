# Severity

Every finding in a review of this repository takes one of three severities.

- **MUST_FIX**: the change loses or corrupts data, reads or changes rows it should not, breaks a release that is still running, cannot be deployed to an installation a supported release runs on, or lets a caller do what it is not allowed to. It must not merge as it is.
- **SHOULD_FIX**: the change breaks a written convention of this repository, or is wrong only in a case that is rare but reachable.
- **SUGGESTION**: anything that would make the code clearer without changing what it does.
