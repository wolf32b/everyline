from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from . import __version__
from .check import Problem, Report, check

DESCRIPTION = """\
Find out what every line of a file does: remove it, run a command, and see what
changes. Works with any text file and any command. Your files are not touched:
the command runs in temporary copies of the project."""

EXAMPLES = """\
examples:
  everyline tsconfig.json -- npx tsc --noEmit
  everyline setup.cfg --lines 10-40 -- mypy src
  everyline Makefile -c "make clean && make"
  everyline .gitignore --in-place -- git ls-files --others --exclude-standard"""


def _range(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)(?:-(\d+))?", value)
    if not match:
        raise argparse.ArgumentTypeError("use a line or a range, such as 12 or 10-40")
    first = int(match[1])
    return first, int(match[2] or first)


def _positive(kind):
    def convert(value: str):
        number = kind(value)
        if number <= 0:
            raise ValueError
        return number

    convert.__name__ = "positive number"
    return convert


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="everyline",
        usage="everyline FILE [options] -- COMMAND ...",
        description=DESCRIPTION,
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("file", metavar="FILE", help="the file to examine")
    parser.add_argument("-c", "--shell", metavar="COMMAND", help="a command line for the shell, in place of -- COMMAND")
    parser.add_argument("--lines", type=_range, metavar="A-B", help="examine only these lines")
    parser.add_argument("--idle", action="store_true", help="show only what made no difference")
    parser.add_argument(
        "--with",
        dest="extra",
        action="append",
        default=[],
        metavar="PATH",
        help="also copy this path, which Git ignores (such as node_modules or .git); repeatable",
    )
    parser.add_argument(
        "--in-place",
        action="store_true",
        help="run in the project itself and restore FILE afterwards; other files the command changes stay changed",
    )
    parser.add_argument(
        "-j",
        "--jobs",
        type=_positive(int),
        default=max(1, (os.cpu_count() or 2) // 2),
        metavar="N",
        help="copies to work with at the same time (default: half the processors)",
    )
    parser.add_argument(
        "--timeout",
        type=_positive(float),
        metavar="SECONDS",
        help="limit for one run (default: 10 times the first run, at least 30)",
    )
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    parser.add_argument("--fail-idle", action="store_true", help="exit with 1 if a line made no difference")
    parser.add_argument("--version", action="version", version=f"everyline {__version__}")
    return parser


def _project_root(file: Path) -> Path:
    """The Git repository around the current folder, or else the current folder."""
    here = Path.cwd().resolve()
    return here if here in file.parents else file.parent


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    command: list[str] = []
    if "--" in argv:
        position = argv.index("--")
        argv, command = argv[:position], argv[position + 1 :]
    parser = _parser()
    options = parser.parse_args(argv)
    if bool(command) == bool(options.shell):
        parser.error("give a command, either after -- or with -c")
    file = Path(options.file).resolve()
    if not file.is_file():
        parser.error(f"{options.file} is not a file")
    root = _project_root(file)
    for name in options.extra:
        if not (root / name).exists():
            parser.error(f"--with {name}: no such path")

    show = sys.stderr.isatty() and not options.json

    def progress(done: int, known: int) -> None:
        if show:
            print(f"\r{done}/{known} ", end="", file=sys.stderr, flush=True)

    try:
        report = check(
            root,
            file.relative_to(root),
            options.shell or command,
            jobs=options.jobs,
            lines=options.lines,
            extra=options.extra,
            in_place=options.in_place,
            timeout=options.timeout,
            progress=progress,
        )
    except Problem as problem:
        print(f"everyline: {problem}", file=sys.stderr)
        return 2
    except (OSError, subprocess.SubprocessError) as error:
        print(f"everyline: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\neveryline: stopped", file=sys.stderr)
        return 130
    finally:
        if show:
            print("\r" + " " * 20 + "\r", end="", file=sys.stderr, flush=True)
    text = _as_json(report) if options.json else _as_text(report, options.idle)
    encoding = sys.stdout.encoding or "utf-8"
    print(text.encode(encoding, "replace").decode(encoding))
    return 1 if options.fail_idle and report.idle else 0


def _cut(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 3] + "..."


def _as_text(report: Report, only_idle: bool) -> str:
    out = []
    for finding in report.findings:
        part = finding.part
        if only_idle and finding.effect is not None:
            continue
        numbers = f"{part.first}-{part.last}" if part.is_block else str(part.first)
        text = "  " * (0 if only_idle else finding.depth) + part.text
        mark = "=" if finding.effect is None else "*"
        out.append(f"{mark} {numbers:>9}  {_cut(text, 100)}")
        if finding.effect is not None:
            out.append(f"{'':14}{_cut(finding.effect, 160)}")
    idle = len(report.idle)
    total = len(report.findings)
    if out:
        out.append("")
    out.append(
        f"{idle} of {total} parts made no difference (marked =). Compared: {report.compared}. {report.runs} runs."
    )
    if idle:
        out.append("That is only about this command: such a line may still matter for another one.")
    if report.together:
        out.append(f"Careful: removing all of them at once does make a difference: {_cut(report.together, 160)}")
    if report.code != 0:
        out.append(f"Note: the command already ends with exit code {report.code} on the unchanged file.")
    return "\n".join(out)


def _as_json(report: Report) -> str:
    return json.dumps(
        {
            "file": report.file,
            "exit_code": report.code,
            "runs": report.runs,
            "compared": report.compared,
            "without_all_idle": report.together,
            "parts": [
                {
                    "first": finding.part.first,
                    "last": finding.part.last,
                    "text": finding.part.text,
                    "effect": finding.effect,
                }
                for finding in report.findings
            ],
        },
        indent=2,
        ensure_ascii=True,
    )
