---
name: open-issues
description: Summarize a repository's open issues. Use it when asked what is open or what to work on next.
allowed-tools: Bash(gh issue list *) PowerShell(gh issue list *)
---
# Open issues

List the fifty most recently opened issues, then group them by label, an issue with several labels under each of them and one with none under Unlabeled:

```bash
gh issue list --state open --limit 50
```

Name the first three of each group in the order the listing gives them, with their numbers.
