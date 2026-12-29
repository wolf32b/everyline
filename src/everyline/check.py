"""Remove the parts of a file one at a time and compare what the command does."""

from __future__ import annotations

import os
import queue
import tempfile
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from .parts import Part, remove, split
from .runner import Command, Result, Workspace, copy_project, project_files, timed

BACKUP = ".everyline-backup"


class Problem(Exception):
    """Something the user has to change before the check can run."""


@dataclass
class Finding:
    part: Part
    effect: str | None  # None: no difference seen.
    depth: int = 0


@dataclass
class Report:
    file: str
    code: int
    findings: list[Finding] = field(default_factory=list)
    compared: str = "output, exit code and written files"
    runs: int = 0
    together: str | None = None  # What happens without all the idle parts.

    @property
    def idle(self) -> list[Part]:
        return [finding.part for finding in self.findings if finding.effect is None]


def check(
    root: Path,
    target: Path,
    command: Command,
    *,
    jobs: int = 1,
    lines: tuple[int, int] | None = None,
    extra: Sequence[str] = (),
    in_place: bool = False,
    timeout: float | None = None,
    progress: Callable[[int, int], None] = lambda done, known: None,
) -> Report:
    source = (root / target).read_bytes()
    try:
        text = source.decode("utf-8")
    except UnicodeDecodeError:
        raise Problem(f"{target} is not UTF-8 text.") from None
    parts = split(text, target.name)
    if lines:
        parts = _within(parts, *lines)
    if not parts:
        raise Problem(f"There is nothing to remove in {target}.")

    with _workspaces(root, target, extra, in_place, 1 if in_place else jobs) as pool:

        def run(content: bytes, limit: float | None) -> Result:
            workspace = pool.get()
            try:
                return workspace.run(content, command, limit)
            finally:
                pool.put(workspace)

        first, seconds = timed(lambda: run(source, timeout))
        if first.code is None:
            raise Problem(f"The command did not finish within {timeout:g} seconds on the unchanged file.")
        second = run(source, timeout)
        base = _Baseline(first, second)
        limit = timeout or max(30.0, seconds * 10)
        report = Report(target.as_posix(), first.code, compared=base.compared, runs=2)
        known = len(parts)

        def without(removed: list[Part]) -> str | None:
            return base.difference(run(remove(text, removed, target.name).encode("utf-8"), limit))

        with ThreadPoolExecutor(pool.qsize()) as workers:
            level = [(part, 0) for part in parts]
            effects = {}
            children = {}
            while level:
                results = workers.map(lambda item: without([item[0]]), level)
                following = []
                for (part, depth), effect in zip(level, results, strict=True):
                    report.runs += 1
                    progress(report.runs - 2, known)
                    effects[part.first, part.last] = effect
                    # If the whole block makes no difference, neither do its lines.
                    if effect is not None and part.children:
                        children[part.first, part.last] = part.children
                        following += [(child, depth + 1) for child in part.children]
                        known += len(part.children)
                level = following

        def add(items: list[Part], depth: int) -> None:
            for part in items:
                key = part.first, part.last
                report.findings.append(Finding(part, effects[key], depth))
                add(children.get(key, []), depth + 1)

        add(parts, 0)
        if len(report.idle) > 1:
            report.together = without(report.idle)
            report.runs += 1
    return report


class _Baseline:
    """The unchanged file's result, limited to what is the same in two runs."""

    def __init__(self, first: Result, second: Result) -> None:
        self.first = first
        if first.code != second.code:
            raise Problem(
                "The command gives a different exit code each time "
                f"({first.code}, then {second.code}), so a comparison would mean nothing."
            )
        self.use_output = first.output == second.output
        self.sorted_only = not self.use_output and self._sorted(first) == self._sorted(second)
        self.unstable = {name for name, _ in first.files ^ second.files}
        kinds = ["output"] if self.use_output or self.sorted_only else []
        self.compared = ", ".join([*kinds, "exit code"]) + " and written files"

    @staticmethod
    def _sorted(result: Result) -> list[str]:
        return sorted(result.output.splitlines())

    def difference(self, result: Result) -> str | None:
        if result.code is None:
            return "does not finish"
        notes = []
        if result.code != self.first.code:
            notes.append(f"exit code {self.first.code} -> {result.code}")
        old, new = self.first.output.splitlines(), result.output.splitlines()
        if self.sorted_only:
            old, new = sorted(old), sorted(new)
        if (self.use_output or self.sorted_only) and old != new:
            seen, now = set(old), set(new)
            added = [line.strip() for line in new if line not in seen and line.strip()]
            missing = [line.strip() for line in old if line not in now and line.strip()]
            if added:
                notes.append("new output: " + _telling(added))
            elif missing:
                notes.append("no longer prints: " + missing[0])
            else:
                notes.append("the same output lines, in another order or number")
        elif notes and new:
            notes.append("output: " + _telling([line.strip() for line in new if line.strip()] or [""]))
        files = {name for name, _ in self.first.files ^ result.files} - self.unstable
        if files:
            names = sorted(files)
            more = f" and {len(names) - 1} more" if len(names) > 1 else ""
            notes.append(f"writes {names[0]}{more} differently")
        return "; ".join(notes) or None


def _telling(lines: list[str]) -> str:
    """The start of the new output; for a Python traceback, its last line."""
    if any(line.startswith("Traceback (most recent") for line in lines):
        return lines[-1]
    if len(lines) > 1 and len(lines[0]) < 20:
        return f"{lines[0]} {lines[1]}"
    return lines[0]


def _within(parts: list[Part], first: int, last: int) -> list[Part]:
    found = []
    for part in parts:
        if first <= part.first and part.last <= last:
            found.append(part)
        elif part.first <= last and first <= part.last:
            found += _within(part.children, first, last)
    return found


@contextmanager
def _workspaces(
    root: Path, target: Path, extra: Sequence[str], in_place: bool, jobs: int
) -> Iterator[queue.Queue[Workspace]]:
    pool: queue.Queue[Workspace] = queue.Queue()
    if in_place:
        path = root / target
        backup = path.with_name(path.name + BACKUP)
        try:
            with open(backup, "xb") as file:
                file.write(path.read_bytes())
        except FileExistsError:
            raise Problem(
                f"{backup.name} exists: an earlier check was stopped halfway, or one is running. "
                f"Compare it with {path.name}, keep the right one, and delete the backup."
            ) from None
        try:
            pool.put(Workspace(root, target))
            yield pool
        finally:
            os.replace(backup, path)
        return
    files = project_files(root, extra)
    if target not in files:
        files.append(target)
    with tempfile.TemporaryDirectory(prefix="everyline-", ignore_cleanup_errors=True) as folder:
        for number in range(jobs):
            copy = Path(folder).resolve() / str(number) / root.resolve().name
            copy_project(root, files, copy)
            pool.put(Workspace(copy, target, source=root))
        yield pool
