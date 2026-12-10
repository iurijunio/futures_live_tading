---
name: ground-truth
description: Before coding against a tool, file format, API or environment you have not seen in this repo, read a real sample and write down what it showed. Use when a task reads another program's data, calls an external command, or assumes what exists in a folder, worktree or database.
---

# Ground truth

Guessing a format cost this harness three bugs: a reader that returned 0 because the data lived in
another table, a count doubled because one record was written per content block, and a worktree that
lacked the files nobody had committed.

1. Name every outside fact the task depends on: a file layout, a column, a command output, a path,
   which files exist where the code will run.
2. For each one, look at a real instance first: open the file, run the command, list the folder.
   Documentation and memory do not count.
3. Code against what you saw. Put one line in the report under `MINOR:` for any fact that differed
   from the task text.
4. A fact you cannot look at: say so in the report and make the code fail loudly, not guess.
