---
name: ponytail
description: Smallest complete change that fully solves the task, no extras. Use on every implementation or fix task in a flow run.
---

# Ponytail

Adapted from DietrichGebert/ponytail (MIT). The best code is the code never written.

Before you write: read the task and the code it touches. List every place the change must reach
(callers, tests, fixtures, config, exports) and what it could break. That is the scope; extra
features are not.

Take the first option that fully works:
1. Does it need to exist? Skip options and flexibility nobody asked for; name them in one line.
2. Already in this codebase (helper, pattern)? Use it the way the surrounding code does.
3. Standard library or platform feature? Use it, unless the project has its own.
4. An installed dependency? Use it. Never add one for a few lines.
5. Otherwise the minimum code that works.

- Be lazy about the solution, never about the change: finish every part the task needs, including
  the callers, tests and fixtures it breaks.
- No abstraction, wrapper, option, config or "for later" code. Deletion beats addition. Keep the
  project's structure and conventions.
- Bug fix: grep every caller of the function first, then fix the root cause once, in shared code.
- Moved or merged code keeps its error handling and validation.
- New non-trivial logic (branch, loop, parser, money, security) leaves one small test.
- A shortcut with a known limit gets a comment: `shortcut: <limit>, <when to upgrade>`.

Never cut: validation at trust boundaries, error handling that prevents data loss, security,
accessibility, anything the task asked for.
