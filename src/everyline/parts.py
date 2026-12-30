"""Split a text file into the parts that can be removed one at a time.

A part is a line, or a block: a line that opens a bracket, a section or an
indented body, together with everything that belongs to it. Blocks contain the
smaller parts inside them. The splitting is based on the shape of the text, not
on a parser per format, so it works for any language that uses brackets,
indentation or ``[sections]``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePath

_HASH = ("#",)
_SLASH = ("//", "/*", "*/", "* ")
_COMMENTS: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(
        (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts", ".json", ".jsonc", ".json5"),
        _SLASH,
    ),
    **dict.fromkeys((".c", ".h", ".cpp", ".hpp", ".cs", ".go", ".java", ".kt", ".rs", ".swift", ".scss"), _SLASH),
    **dict.fromkeys((".gradle", ".kts", ".dart", ".proto"), _SLASH),
    ".css": ("/*", "*/", "* "),
    **dict.fromkeys((".ini", ".cfg", ".conf"), ("#", ";")),
    ".sql": ("--",),
    ".lua": ("--",),
    **dict.fromkeys((".md", ".txt", ".html", ".xml", ".csv"), ()),
}
_JSON = {".json", ".jsonc", ".json5"}
_YAML = {".yml", ".yaml"}
_SECTIONED = {".toml", ".ini", ".cfg", ".conf"}
_SECTION = re.compile(r"\[+[^\[\]]+\]+\s*(?:[#;].*)?$")
_STRING = re.compile(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`")
_OPEN = {"(": ")", "[": "]", "{": "}"}


@dataclass
class Part:
    """Lines ``first`` to ``last`` of a file (counted from 1, both included)."""

    first: int
    last: int
    text: str
    children: list[Part] = field(default_factory=list)

    @property
    def is_block(self) -> bool:
        return self.last > self.first


def comment_prefixes(name: str) -> tuple[str, ...]:
    path = PurePath(name)
    if path.name.lower() in ("requirements.txt", "cmakelists.txt", "robots.txt"):
        return _HASH
    return _COMMENTS.get(path.suffix.lower(), _HASH)


def split(text: str, name: str = "") -> list[Part]:
    """Return the top-level parts of ``text``; ``name`` tells the kind of file."""
    lines = text.splitlines()
    comments = comment_prefixes(name)
    suffix = PurePath(name).suffix.lower()
    sectioned = suffix in _SECTIONED or PurePath(name).name in (".flake8", ".coveragerc", ".editorconfig")
    ends, inner = _block_ends(lines, comments, sectioned, suffix in _YAML)

    def collect(first: int, stop: int) -> list[Part]:
        found = []
        i = first
        while i < stop:
            line = lines[i].strip()
            if not line or (comments and line.startswith(comments)):
                i += 1
                continue
            last = min(ends.get(i, i), stop - 1)
            children = collect(i + 1, inner.get(i, last + 1)) if last > i else []
            found.append(Part(i + 1, last + 1, line, children))
            i = last + 1
        return found

    parts = collect(0, len(lines))
    if suffix in _JSON and len(parts) == 1 and parts[0].text in ("{", "["):
        # Without the outer brackets there is no document left to compare.
        return parts[0].children
    return parts


def remove(text: str, parts: list[Part], name: str = "") -> str:
    """Return ``text`` without the given parts."""
    lines = text.splitlines(keepends=True)
    gone = {number - 1 for part in parts for number in range(part.first, part.last + 1)}
    kept = [line for index, line in enumerate(lines) if index not in gone]
    suffix = PurePath(name).suffix.lower()
    if suffix in (".py", ".pyi"):
        kept = _fill_empty_bodies(lines, gone)
    elif suffix == ".json":
        _drop_trailing_commas(kept)
    return "".join(kept)


def _fill_empty_bodies(lines: list[str], gone: set[int]) -> list[str]:
    """Put ``pass`` where a Python function, loop or condition lost its whole body."""
    kept: list[str] = []
    above = ""  # The last line of code that stays.
    gap = ""  # The first line of code that was removed after it.

    def fill(below: str) -> None:
        opens = above.split(" #")[0].rstrip().endswith(":") and _indent(above) < _indent(gap)
        if gap and opens and (not below or _indent(below) <= _indent(above)):
            kept.append(gap[: len(gap) - len(gap.lstrip())] + "pass\n")

    for index, line in enumerate(lines):
        code = bool(line.strip()) and not line.strip().startswith("#")
        if index in gone:
            gap = gap or (line if code else "")
            continue
        if code:
            fill(line)
            above, gap = line, ""
        kept.append(line)
    fill("")
    return kept


def _drop_trailing_commas(lines: list[str]) -> None:
    """JSON allows no comma after the last item, so removing that item needs a fix."""
    previous: int | None = None
    for index, line in enumerate(lines):
        if not line.strip():
            continue
        if previous is not None and line.strip()[0] in "]}":
            body = lines[previous].rstrip()
            if body.endswith(","):
                lines[previous] = body[:-1] + lines[previous][len(body) :]
        previous = index


def _indent(line: str) -> int:
    return len(line.expandtabs(8)) - len(line.expandtabs(8).lstrip())


def _block_ends(
    lines: list[str], comments: tuple[str, ...], sectioned: bool, yaml: bool = False
) -> tuple[dict[int, int], dict[int, int]]:
    """Find where every block ends, and where the parts inside it end.

    Line numbers are counted from 0. The first value maps the first line of a
    block to its last line. The second maps it to the line after its last inner
    part, for blocks that end with a line that is not a part of its own.
    """
    ends: dict[int, int] = {}
    inner: dict[int, int] = {}
    stack: list[tuple[str, int]] = []
    quote: str | None = None
    quote_start = 0
    code: list[int] = []
    inside: dict[int, bool] = {}
    for i, line in enumerate(lines):
        inside[i] = bool(stack) or quote is not None
        rest = line
        if quote:
            if quote not in rest:
                continue
            rest = rest.split(quote, 1)[1]
            quote = None
            ends[quote_start] = max(i, ends.get(quote_start, i))
            inner[quote_start] = quote_start  # Lines of a long string are not tried.
        bare = rest.strip()
        if not bare or (comments and bare.startswith(comments)):
            continue
        code.append(i)
        for mark in ('"""', "'''"):
            if rest.count(mark) % 2:
                quote, quote_start = mark, i
                rest = rest.split(mark, 1)[0]
                break
        rest = _STRING.sub("", rest)
        for prefix in comments:
            if prefix in ("#", "//", ";"):
                rest = re.split(r"(?:^|\s)" + re.escape(prefix), rest, maxsplit=1)[0]
        for char in rest:
            if char in _OPEN:
                stack.append((_OPEN[char], i))
            elif stack and char == stack[-1][0]:
                start = stack.pop()[1]
                if start != i:
                    ends[start] = max(i, ends.get(start, i))
                    if line.strip()[0] in _OPEN.values():
                        inner[start] = i
    outside = [i for i in code if not inside[i]]

    def belongs(line: str, head: str) -> bool:
        if _indent(line) != _indent(head):
            return _indent(line) > _indent(head)
        # YAML allows the items of a list at the level of their key.
        return yaml and line.lstrip().startswith("- ") and not head.lstrip().startswith("- ")

    # An indented body belongs to the line above it.
    for position, i in enumerate(outside):
        last = i
        for j in outside[position + 1 :]:
            if not belongs(lines[j], lines[i]):
                break
            last = max(j, ends.get(j, j))
        if last > i:
            ends[i] = max(last, ends.get(i, i))
    if sectioned:
        heads = [i for i in outside if _SECTION.match(lines[i].strip())]
        for head, following in zip(heads, [*heads, len(lines)][1:], strict=True):
            body = [i for i in outside if head < i < following]
            if body:
                ends[head] = max(ends.get(i, i) for i in body)
    return ends, inner
