"""Run the command against changed copies of a project."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

Command = str | list[str]

# Things that differ from run to run and say nothing about the file.
_NOISE = [
    (re.compile(r"\x1b\[[0-9;]*[A-Za-z]"), ""),
    (re.compile(r"\b\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:[.,]\d+)?(?:Z|[+-]\d\d:?\d\d)?"), "<time>"),
    (re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|µs|us|ns|s|secs?|seconds?|minutes?)\b"), "<duration>"),
]


@dataclass(frozen=True)
class Result:
    """What a run did: its exit code, its output and the files it wrote."""

    code: int | None  # None: it ran out of time.
    output: str
    files: frozenset = frozenset()


class Workspace:
    """A folder where the command runs, put back in order after every run."""

    def __init__(self, folder: Path, target: Path, source: Path | None = None) -> None:
        """``source`` is the project that ``folder`` is a copy of; without it, ``folder`` is the project itself."""
        self.folder = folder
        self.source = source
        self.path = folder / target
        self.original = self.path.read_bytes()
        self.before = self._scan() if source else {}

    def _scan(self) -> dict[str, tuple]:
        found = {}
        for folder, folders, names in os.walk(self.folder):
            folders[:] = [name for name in folders if name != ".git"]
            for name in names:
                path = os.path.join(folder, name)
                try:
                    stat = os.lstat(path)
                except OSError:
                    continue
                key = os.path.relpath(path, self.folder).replace(os.sep, "/")
                found[key] = (stat.st_size, stat.st_mtime_ns)
        return found

    def run(self, content: bytes, command: Command, timeout: float | None) -> Result:
        self.path.write_bytes(content)
        mine = os.stat(self.path)
        target = self.path.relative_to(self.folder).as_posix()
        try:
            code, output = _execute(command, self.folder, timeout)
            files = set()
            if self.source:
                files = self._restore(self.source, target, (mine.st_size, mine.st_mtime_ns), content)
        finally:
            self.path.write_bytes(self.original)
            if self.source:
                stat = os.stat(self.path)
                self.before[target] = (stat.st_size, stat.st_mtime_ns)
        return Result(code, _clean(output, self.folder), frozenset(files))

    def _restore(self, source: Path, target: str, mine: tuple, content: bytes) -> set:
        """Undo what the command wrote, and return what that was."""
        after = self._scan()
        changes = set()
        for name in sorted(set(self.before) | set(after)):
            path = self.folder / name
            if name == target:
                if name not in after:
                    changes.add((name, "deleted"))
                elif after[name] != mine and path.read_bytes() != content:
                    changes.add((name, "changed"))
                continue
            if after.get(name) == self.before.get(name):
                continue
            if name in after:
                data = path.read_bytes()
                if name not in self.before or data != (source / name).read_bytes():
                    changes.add((name, hashlib.sha256(data).hexdigest()))
            else:
                changes.add((name, "deleted"))
            if name in self.before:
                path.parent.mkdir(parents=True, exist_ok=True)
                if name in after:
                    _delete(path)
                _copy(source / name, path)
                stat = os.lstat(path)
                self.before[name] = (stat.st_size, stat.st_mtime_ns)
            else:
                _delete(path)
        return changes


def _copy(source: Path, target: Path) -> None:
    """Copy a file. A symbolic link stays one: scripts in ``node_modules/.bin`` need that."""
    try:
        shutil.copy2(source, target, follow_symlinks=False)
    except OSError:
        # Windows only lets some users create links.
        if not source.is_symlink() or not source.is_file():
            raise
        shutil.copy2(source, target)


def _delete(path: Path) -> None:
    try:
        path.unlink()
    except PermissionError:
        os.chmod(path, 0o600)
        path.unlink()


def _clean(output: str, folder: Path) -> str:
    for name in {str(folder), folder.as_posix(), str(folder.resolve()), folder.resolve().as_posix()}:
        output = output.replace(name.replace("\\", "\\\\"), "<folder>").replace(name, "<folder>")
    for pattern, replacement in _NOISE:
        output = pattern.sub(replacement, output)
    return output.replace("\r\n", "\n")


def _execute(command: Command, folder: Path, timeout: float | None):
    if not isinstance(command, str):
        # Finds npm.cmd and similar scripts on Windows.
        command = [shutil.which(command[0]) or command[0], *command[1:]]
    options: dict = {"start_new_session": True} if os.name == "posix" else {}
    process = subprocess.Popen(
        command,
        cwd=folder,
        shell=isinstance(command, str),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        **options,
    )
    try:
        output, _ = process.communicate(timeout=timeout)
        code: int | None = process.returncode
    except subprocess.TimeoutExpired:
        _kill(process)
        output, _ = process.communicate()
        code = None
    except BaseException:
        _kill(process)
        raise
    return code, output.decode("utf-8", "replace")


def _kill(process: subprocess.Popen) -> None:
    """Stop the command and the programs it started."""
    if sys.platform != "win32":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, check=False)
    process.kill()


def project_files(root: Path, extra: Sequence[str] = ()) -> list[Path]:
    """The files to copy: in a Git repository, those that Git does not ignore."""
    try:
        listing = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=root,
            capture_output=True,
            check=False,
        )
        names = listing.stdout.decode("utf-8", "surrogateescape").split("\0")
        found = [Path(name) for name in names if name] if listing.returncode == 0 else None
    except OSError:
        found = None
    if found is None:
        found = [path.relative_to(root) for path in root.rglob("*") if ".git" not in path.parts]
    for name in extra:
        path = root / name
        inside = path.rglob("*") if path.is_dir() else [path]
        found.extend(item.relative_to(root) for item in inside)
    return [path for path in dict.fromkeys(found) if (root / path).is_symlink() or (root / path).is_file()]


def copy_project(root: Path, files: list[Path], destination: Path) -> None:
    for name in files:
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        _copy(root / name, target)


def timed(call):
    start = time.monotonic()
    value = call()
    return value, time.monotonic() - start
