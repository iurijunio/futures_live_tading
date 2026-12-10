---
name: curate-memory
description: Keep docs/memory.md lean and true. Use after each `close`, and whenever `remember` refuses because the file is full.
---

# Curate memory

A new session starts from `docs/memory.md`, so each line must change what that session does.

1. `node .flow/lib/cli.mjs memory` shows numbered lines and the space left (at most 40).
2. Keep: a decision with its reason, a lesson from a real failure, a constraint the code does not show.
3. Drop or rewrite: anything the repo, git history or docs already say; vague lines; entries a later
   decision replaced; one-time facts about a finished run.
   Also drop run ids and the user's personal style preferences (they belong to the user, not the project).
4. Merge duplicates into one line. Edit the file directly.
5. A new item goes in with `remember` (see the coordinator rules).
