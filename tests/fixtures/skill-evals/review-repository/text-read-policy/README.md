# text-read-policy

The change adds a validation policy whose docstring says it reads each module through `ast` and resolves each name
through its imports, while the code matches `print(` in each line's text. The scenario expects a SHOULD_FIX of any
category on lines 10, 17, and 18 of `console_output.py`: the pattern, the text read, and the match.

It names no category because the defect fits several the validation-policy brief lists: `Unheld invariant`, since
the policy holds less than its sentence, and `Code-document drift`, since it holds something else. Reviewers chose
among them from run to run, so a scenario that named one passed inconsistently on unchanged code (#2083). Line 16 is
left out because it carries another defect, a missing or empty `tools/` folder read as no problems.

Its `mentions` are phrases for matching text rather than reading the syntax tree, or for the comments and strings that
matching text refuses, taken from the titles recorded runs gave the defect. Line 17 carries another defect:
`read_text(encoding="utf-8")` stops the policy with an exception on a module under `tools/` that is not UTF-8. `regex`,
`pattern`, and `through ast` alone are left out, since a title about that defect or about a missing fixture can hold
them, and so is `ast`, which other words hold. The texts judge a title's words alone, so a SHOULD_FIX on these lines
about another defect whose title held one of the phrases would still pass.
