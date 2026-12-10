---
name: fix-from-review
description: Fix exactly the BLOCKING items of a review, one by one, and prove each. Use in the fix stage of a flow run, when the task file lists review findings.
---

# Fix from review

There is one fix round. Each item must land.

1. Take the BLOCKING list from the task file. Ignore MINOR and SUGGEST unless the task says otherwise.
2. For each item, open the `file:line` first. If the problem is not there, say so in the report;
   do not invent a change.
3. Fix the cause the item names, in the place it names. No other edit.
4. After all items, run `node .flow/lib/cli.mjs check` and the done-when check.
5. Report in the usual shape. Under `MINOR:` one line per item: `fixed: <file:line> what changed` or
   `not fixed: <file:line> why`. A new problem you caused or found goes under `BLOCKING:`. `EVIDENCE:`
   is the `check` or done-when run.
