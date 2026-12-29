# everyline

**Find out what every line of a config file does: remove it, run a command, and see what changes.**

Every project has a config file nobody dares to touch. Half of it was copied from somewhere, and nobody
remembers why the rest is there. `everyline` does not guess. It takes the lines out one at a time, runs
your command each time, and tells you what broke.

```console
$ everyline tool.ini -- python tool.py
*       1-3  [display]
              new output: colour default
*         2    colour = red
              new output: colour default
=         3    legacy_mode = on
*       4-5  [server]
              exit code 0 -> 1; new output: KeyError: 'server'
*         5    port = 8080
              exit code 0 -> 1; new output: KeyError: 'port'

1 of 5 parts made no difference (marked =). Compared: output, exit code and written files. 7 runs.
That is only about this command: such a line may still matter for another one.
```

It works with any text file and any command: a `tsconfig.json` and the compiler, a linter's ignore list, a
`Makefile`, compiler flags, a `.gitignore`, even a script and its tests. There is no setup and it has no
dependencies.

## Install

It needs Python 3.10 or newer, whatever language your project is in.

```console
pipx install git+https://github.com/wolf32b/everyline
```

## Use

```console
everyline FILE [options] -- COMMAND ...
```

| To find out | Run |
| --- | --- |
| which compiler options change the result | `everyline tsconfig.json --with node_modules -- npx tsc` |
| which lint exceptions are out of date | `everyline ruff.toml -- ruff check --no-cache .` |
| which mypy settings are still needed | `everyline mypy.ini -- mypy src` |
| which `.gitignore` patterns match something | `everyline .gitignore --in-place -- git ls-files --others --exclude-standard` |
| which lines of a script its tests do not notice | `everyline script.py -- python -m pytest -q` |

Options:

- `--lines 10-40` looks at only a part of the file.
- `--idle` shows only what made no difference.
- `--with PATH` also copies something Git ignores, such as `node_modules` or `.git`. Repeat it for more.
- `--in-place` runs in the project itself instead of a copy.
- `-c "COMMAND"` runs a shell command line, for pipes and `&&`.
- `-j N` sets how many runs happen at the same time, `--timeout SECONDS` limits each one.
- `--json` prints the result for other programs, `--fail-idle` exits with 1 if a line made no difference.

## How it works

1. It copies your project to temporary folders, without the files Git ignores. **Your own files are not changed.**
2. It runs the command twice on the unchanged file. Whatever differs between those two runs is not compared later.
   Times, dates and folder names in the output are not compared either.
3. It removes one part, runs the command, and compares the output, the exit code and the files the command wrote.
   Then it puts the copy back as it was.
4. A part is a line or a block: a `[section]`, brackets, or an indented body. It tries a block first. If the whole
   block makes no difference, its lines are skipped. If it does, each line inside it gets its turn.
5. At the end it removes everything that made no difference at once. Two lines can stand in for each other, and then
   each one looks useless until both are gone. `everyline` tells you when that happens.

The time it takes is about the number of parts times the time of one run, divided by `-j`. Use a fast command,
or `--lines`.

## What the answer does not mean

"No difference" means that *this command, today* did the same without the line. It does not mean the line is useless:

- A lint rule that your code already follows makes no difference until someone breaks it. So look at a linter's
  *ignore* list with this, not at the rules it turns on.
- The line may matter on another operating system, in production, or for a command you did not run.
- A command that prints little shows little. Choose one that prints or writes as much as possible, such as
  `ruff check --show-settings` or `tsc --showConfig`.

Let it tell you where to look, then decide yourself.

`--in-place` is for commands that need the real folder. It restores the file you examine, also after Ctrl+C. It does
not undo what the command does to other files. If it is killed halfway, the original is in `FILE.everyline-backup`.

Files are split by their shape (brackets, indentation, sections), not by a parser for each format. Removing a line can
therefore leave a file that does not parse. That shows up as a difference, so it never makes a line look useless.

## Similar tools

- [C-Vise](https://github.com/marxin/cvise) and [Shrink Ray](https://github.com/DRMacIver/shrinkray) also delete parts
  and rerun a command. They look for the smallest file that still shows a bug. `everyline` reports what each part is for.
- Mutation testing tools, such as [mutmut](https://github.com/boxed/mutmut), change code in many ways to test your
  tests, one language at a time. They go much deeper into code, and do not look at config files.

## Contributing

Bug reports are welcome, above all a file that is split in the wrong places. See [CONTRIBUTING.md](CONTRIBUTING.md).

This project was written with the help of Claude Code.

[MIT licence](LICENSE)
