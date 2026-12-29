import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from everyline.check import BACKUP, Problem, check
from everyline.cli import main

# Prints the settings it knows, and fails without "need".
TOOL = """\
import sys
settings = dict(line.split("=") for line in open("app.conf") if "=" in line)
for name in ("color", "need"):
    print(name, settings.get(name, "default").strip())
sys.exit("need" not in settings)
"""


@pytest.fixture
def project(tmp_path):
    (tmp_path / "tool.py").write_text(TOOL)
    (tmp_path / "app.conf").write_text("color=red\nold=1\nneed=yes\n")
    return tmp_path


def run(project, script="tool.py", file="app.conf", **options):
    return check(project, Path(file), [sys.executable, script], **options)


def effects(report):
    return {finding.part.text: finding.effect for finding in report.findings}


def test_says_what_each_line_does(project):
    report = run(project)
    assert effects(report) == {
        "color=red": "new output: color default",
        "old=1": None,
        "need=yes": "exit code 0 -> 1; new output: need default",
    }
    assert report.code == 0
    assert report.runs == 5


def test_more_jobs_give_the_same_answer(project):
    assert effects(run(project, jobs=3)) == effects(run(project))


def test_the_project_is_not_touched(project):
    (project / "tool.py").write_text(
        "import os; os.path.exists('keep') and os.remove('keep'); open('app.conf', 'a').write('x'); open('new', 'w')"
    )
    (project / "keep").write_text("1")
    before = {path.name: path.read_bytes() for path in project.iterdir()}
    run(project)
    assert {path.name: path.read_bytes() for path in project.iterdir()} == before


def test_written_files_count_as_a_difference(project):
    (project / "tool.py").write_text("open('out.txt', 'w').write(str('old' in open('app.conf').read()))")
    assert effects(run(project)) == {
        "color=red": None,
        "old=1": "writes out.txt differently",
        "need=yes": None,
    }


def test_a_run_does_not_see_files_of_the_run_before(project):
    (project / "tool.py").write_text(
        "import os; print(os.path.exists('left')); open('left', 'w'); open('data', 'a').write('x'); print(open('data').read())"
    )
    (project / "data").write_text("1")
    assert set(effects(run(project)).values()) == {None}


def test_times_and_the_folder_do_not_count(project):
    (project / "tool.py").write_text(
        "import os, time; print('done in %.6fs' % time.perf_counter()); print(os.getcwd())"
    )
    report = run(project, jobs=2)
    assert set(effects(report).values()) == {None}
    assert "output" in report.compared


def test_output_that_always_differs_is_left_out(project):
    (project / "tool.py").write_text("import uuid; print(uuid.uuid4()); open('app.conf').read().index('need')")
    report = run(project)
    assert report.compared == "exit code and written files"
    assert [text for text, effect in effects(report).items() if effect] == ["need=yes"]


def test_output_in_a_random_order_is_sorted(project):
    (project / "tool.py").write_text(
        "import os, random\n"
        "lines = ['a', 'b', 'c', 'd', 'e', open('app.conf').readline()]\n"
        "seed = 'seen' if os.path.exists('/nowhere') else None\n"
        "random.seed(seed); random.shuffle(lines); print('\\n'.join(lines))"
    )
    assert effects(run(project))["need=yes"] is None
    assert effects(run(project))["color=red"] == "new output: old=1"


def test_a_command_with_a_changing_exit_code_is_refused(project):
    (project / "tool.py").write_text("import os, sys; n = os.path.getsize('n'); open('n', 'a').write('x'); sys.exit(n)")
    (project / "n").write_text("")
    with pytest.raises(Problem, match="different exit code"):
        run(project, in_place=True)


def test_an_endless_run_is_stopped(project):
    (project / "tool.py").write_text(
        "import time\nif 'need' not in open('app.conf').read():\n    print('stuck', flush=True); time.sleep(60)"
    )
    assert effects(run(project, timeout=5))["need=yes"] == "does not finish"


def test_lines_in_an_idle_block_are_not_tried(project):
    (project / "app.conf").write_text("[idle]\na=1\nb=2\n[used]\nneed=1\nc=3\n")
    report = run(project)
    assert [(f.part.text, f.depth, f.effect is None) for f in report.findings] == [
        ("[idle]", 0, True),
        ("[used]", 0, False),
        ("need=1", 1, False),
        ("c=3", 1, True),
    ]


def test_says_when_idle_lines_replace_each_other(project):
    (project / "app.conf").write_text("a need\nb need\n")
    (project / "tool.py").write_text("open('app.conf').read().index('need')")
    report = run(project)
    assert len(report.idle) == 2
    assert report.together.startswith("exit code 0 -> 1")


def test_only_the_given_lines(project):
    (project / "app.conf").write_text("[used]\nneed=1\ncolor=1\n[other]\nx=1\n")
    assert list(effects(run(project, lines=(2, 4)))) == ["need=1", "color=1"]


def test_ignored_files_are_copied_only_on_request(project):
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    (project / ".gitignore").write_text("vendor/\n")
    (project / "vendor").mkdir()
    (project / "vendor" / "lib").write_text("1")
    (project / "tool.py").write_text(
        "import os; print(os.path.exists('vendor/lib')); os.path.exists('vendor/lib') or 1/0"
    )
    assert run(project).code == 1
    assert run(project, extra=["vendor"]).code == 0


def test_links_stay_links(project):
    (project / "real").mkdir()
    (project / "real" / "tool.py").write_text("print(__import__('os').path.realpath(__file__)[-12:-8])")
    try:
        (project / "tool").symlink_to(Path("real", "tool.py"))
        (project / "folder").symlink_to("real", target_is_directory=True)
    except OSError:
        pytest.skip("this user cannot create links")
    (project / "tool.py").write_text(
        "import os; assert os.path.islink('tool') and os.path.exists('folder/tool.py'); os.remove('tool')"
    )
    report = run(project)
    assert report.code == 0
    assert set(effects(report).values()) == {None}


def test_in_place_restores_the_file(project):
    (project / "tool.py").write_text("import os; print(os.getcwd()); open('app.conf').read().index('need')")
    before = (project / "app.conf").read_bytes()
    assert effects(run(project, in_place=True))["need=yes"].startswith("exit code 0 -> 1")
    assert (project / "app.conf").read_bytes() == before
    assert not (project / f"app.conf{BACKUP}").exists()


def test_in_place_refuses_to_replace_a_backup(project):
    (project / f"app.conf{BACKUP}").write_text("precious")
    with pytest.raises(Problem, match="exists"):
        run(project, in_place=True)
    assert (project / f"app.conf{BACKUP}").read_text() == "precious"


def test_text_report(project, monkeypatch, capsys):
    monkeypatch.chdir(project)
    assert main(["app.conf", "--", sys.executable, "tool.py"]) == 0
    out = capsys.readouterr().out
    assert "*         1  color=red\n" in out
    assert "=         2  old=1\n" in out
    assert "1 of 3 parts made no difference" in out


def test_json_report_and_exit_code(project, monkeypatch, capsys):
    monkeypatch.chdir(project)
    assert main(["app.conf", "--json", "--fail-idle", "--", sys.executable, "tool.py"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert [part["effect"] is None for part in data["parts"]] == [False, True, False]


def test_shell_command(project, monkeypatch, capsys):
    monkeypatch.chdir(project)
    python = f'"{sys.executable}"'
    assert main(["app.conf", "--idle", "-c", f"{python} tool.py && echo ok"]) == 0
    assert "old=1" in capsys.readouterr().out


def test_file_in_a_subfolder_runs_from_the_current_folder(project, monkeypatch, capsys):
    (project / "conf").mkdir()
    os.replace(project / "app.conf", project / "conf" / "app.conf")
    (project / "tool.py").write_text("open('conf/app.conf').read().index('need')")
    monkeypatch.chdir(project)
    assert main(["conf/app.conf", "--", sys.executable, "tool.py"]) == 0
    assert "2 of 3 parts" in capsys.readouterr().out


@pytest.mark.parametrize("args", [["app.conf"], ["missing", "--", "x"], ["app.conf", "--with", "nope", "--", "x"]])
def test_wrong_use(project, monkeypatch, args):
    monkeypatch.chdir(project)
    with pytest.raises(SystemExit) as stop:
        main(args)
    assert stop.value.code == 2


def test_unknown_command(project, monkeypatch, capsys):
    monkeypatch.chdir(project)
    assert main(["app.conf", "--", "no-such-command-here"]) == 2
    assert "everyline:" in capsys.readouterr().err
