---
name: clean-code
description: Use when implementing, reviewing or refactoring Python code in this repository. Apply readable naming, small functions, explicit errors and behavior tests.
---

Start with a concrete behavior and inspect existing callers. Protect it with a focused test before changing a fragile path.
Use names from the domain. Give each function one purpose at one abstraction level. Separate reads from writes. Prefer explicit arguments and early returns. Remove duplication only when the rule is shared.
Keep configuration and construction out of processing. Validate external data on entry. Catch expected failures at the boundary, retain useful context and keep secrets out of logs. Close resources on failure.
Keep shared state small. Make retries safe and check concurrent writes. Explain only non-obvious constraints in comments.
Review the diff for unrelated churn, run relevant tests and report what remains unverified.

Source: https://github.com/ciembor/agent-rules-books/blob/main/clean-code/clean-code.md
