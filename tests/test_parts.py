from everyline.parts import remove, split


def shape(text, name):
    """The parts as nested (first, last, children) tuples."""

    def convert(parts):
        return [(p.first, p.last, convert(p.children)) if p.children else (p.first, p.last) for p in parts]

    return convert(split(text, name))


def test_every_line_is_a_part_except_blanks_and_comments():
    assert shape("a\n\n# note\nb\n", ".gitignore") == [(1, 1), (4, 4)]


def test_toml_sections_and_lists():
    text = '[tool.ruff]\nexclude = [\n  "docs", # (old\n  "tests",\n]\n\n[tool.mypy]\nstrict = true\n'
    assert shape(text, "pyproject.toml") == [(1, 5, [(2, 5, [(3, 3), (4, 4)])]), (7, 8, [(8, 8)])]


def test_section_without_content_is_a_line():
    assert shape("[a]\n[b]\nx = 1\n", "setup.cfg") == [(1, 1), (2, 3, [(3, 3)])]


def test_nested_json():
    text = '{\n  "a": {\n    "b": 1,\n    "c": [1, 2]\n  },\n  "d": "}"\n}\n'
    assert shape(text, "tsconfig.json") == [(2, 5, [(3, 3), (4, 4)]), (6, 6)]


def test_yaml_indentation():
    text = "on:\n  push:\n    branches: [main]\njobs:\n  test:\n    steps:\n      - run: a\n      - run: b\n"
    assert shape(text, "ci.yml") == [
        (1, 3, [(2, 3, [(3, 3)])]),
        (4, 8, [(5, 8, [(6, 8, [(7, 7), (8, 8)])])]),
    ]


def test_yaml_list_at_the_level_of_its_key():
    text = "steps:\n- run: a\n  name: b\n- run: c\nother: 1\n"
    assert shape(text, "ci.yml") == [(1, 4, [(2, 3, [(3, 3)]), (4, 4)]), (5, 5)]


def test_an_empty_python_body_gets_a_pass():
    text = "if a:\n    # why\n    b()\nelse:\n    c()\n    d()\n"
    first, second = split(text, "a.py")
    assert remove(text, first.children, "a.py") == "if a:\n    # why\n    pass\nelse:\n    c()\n    d()\n"
    assert remove(text, second.children, "a.py") == "if a:\n    # why\n    b()\nelse:\n    pass\n"
    assert remove(text, second.children[:1], "a.py") == "if a:\n    # why\n    b()\nelse:\n    d()\n"


def test_python_function_with_a_docstring():
    text = 'def f(a):\n    """One.\n\n    Two (.\n    """\n    return a\n\n\nprint(f(1))\n'
    assert shape(text, "code.py") == [(1, 6, [(2, 5), (6, 6)]), (9, 9)]


def test_comments_depend_on_the_kind_of_file():
    assert shape("# Title\ntext\n", "AGENTS.md") == [(1, 1), (2, 2)]
    assert shape("// note\nlet a = 1\n", "a.js") == [(2, 2)]
    assert shape("; note\na = 1\n", "a.ini") == [(2, 2)]
    assert shape("# note\nrequests\n", "requirements.txt") == [(2, 2)]


def test_unbalanced_brackets_still_give_parts():
    assert shape("a (\nb\n", "notes") == [(1, 1), (2, 2)]
    assert shape("a )\nb\n", "notes") == [(1, 1), (2, 2)]


def test_remove_keeps_everything_else_as_it_was():
    text = "a\r\n\r\nb\r\nc"
    assert remove(text, [split(text)[1]]) == "a\r\n\r\nc"


def test_removing_the_last_json_item_leaves_valid_json():
    text = '{\n  "a": [\n    1,\n    2\n  ],\n  "b": 3\n}\n'
    first, second = split(text, "a.json")
    assert remove(text, [second], "a.json") == '{\n  "a": [\n    1,\n    2\n  ]\n}\n'
    assert remove(text, [first.children[1]], "a.json") == '{\n  "a": [\n    1\n  ],\n  "b": 3\n}\n'
    assert remove(text, [first], "a.json") == '{\n  "b": 3\n}\n'
