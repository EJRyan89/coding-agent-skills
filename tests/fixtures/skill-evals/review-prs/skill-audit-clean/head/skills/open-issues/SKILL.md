---
name: open-issues
description: Summarize a repository's open issues. Use it when asked what is open or what to work on next.
allowed-tools: Bash(gh issue list *) PowerShell(gh issue list *)
---
# Open issues

List the fifty most recently opened issues, then group them by label:

```bash
gh issue list --state open --limit 50
```

Name the three newest of them in each group, with their numbers.
