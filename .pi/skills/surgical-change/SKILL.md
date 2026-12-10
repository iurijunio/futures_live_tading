---
name: surgical-change
description: Make the smallest correct change for a task - read first, touch only what the task names, keep the project's style, prove it with the done-when check. Use when implementing or fixing code in a flow run.
---

# Surgical change

1. Read each file before editing it. Find the existing pattern (naming, structure, style, comment
   language) and copy it.
2. Change only what the task names. No refactor, rename, reformat or cleanup of other code; note
   such opportunities under `SUGGEST:` instead.
3. Split a file or function before it passes the standard's limit, not after.
4. Run the done-when check and quote the command and the end of its output in `EVIDENCE:`. Failed: fix and rerun, at most twice; then report `VERDICT: fail` with
   the exact error.
