# Changelog

## 0.1.1 (2026-12-30)

- A YAML list written at the level of its key now belongs to that key. Removing the key alone gave a file that does not
  parse.
- The outer brackets of a JSON file are no longer tried as a part.
- When a Python function, loop or condition loses its only line, it gets a `pass`, so the result is about that line and
  not about the syntax.

## 0.1.0 (2026-12-30)

First version. `everyline FILE -- COMMAND` removes the blocks and lines of a file one at a time, runs the command in
copies of the project, and reports what changes in its output, exit code and written files.
