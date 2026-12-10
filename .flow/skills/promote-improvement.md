---
name: promote-improvement
description: Decide what a CANDIDATE from the improvement ledger becomes (check, hook, rule, skill, script or nothing) and apply it. Use after `close`, when `learn` lists CANDIDATE items.
---

# Promote an improvement

After `close`: `node .flow/lib/cli.mjs tokens <run>` and `node .flow/lib/cli.mjs learn`. A HINT, or a role that used far more
than expected: `node .flow/lib/cli.mjs note coordinator tokens <what and why>`.

For each CANDIDATE (seen in 2+ runs), pick the cheapest form that works, in this order:
1. **check or test**: the failure can be detected by a command. Code never forgets.
2. **hook or permission**: the action must never happen. Add it per adapter in `src/adapters`.
3. **role or coordinator rule**: a short line that applies on every run. Costs tokens each session.
4. **skill**: a procedure used only in some cases. Costs tokens only when read.
5. **script or CLI command**: the agent repeats the same steps by hand.
6. **nothing**: a one-off. Resolve as rejected.

Then: relay the item to the user in one line with the form you chose. Only after the user approves,
change the harness, then `node .flow/lib/cli.mjs resolve <agent> <id> promoted <form>`.

Note only what is real (see the coordinator rules). Worker suggestions are recorded by `report`.
