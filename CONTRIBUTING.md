# Contributing

```console
git clone https://github.com/wolf32b/everyline
cd everyline
python -m pip install -e . pytest ruff mypy
python -m pytest
ruff check . && ruff format --check . && mypy src
```

- `parts.py` splits a file into blocks and lines. A file that is split wrongly needs a test in `tests/test_parts.py`.
- `runner.py` copies the project, runs the command and undoes what it wrote.
- `check.py` decides what to remove, and compares the results.
- `cli.py` reads the options and prints the report.

Please add a test that fails without your change, and a line in `CHANGELOG.md`. The tool has no dependencies, and
should stay that way. Using an AI assistant is fine if you understand and have checked what you send.
