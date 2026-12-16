"""Adversary for P1-20 (the build records' odd shapes: seed, style, ai_video). Three sequences across runs that
tests/test_odd_records.py does not run. Reuses its helpers and the film, folder and build fixtures."""
import os

import pytest
from test_brief import build, calls, folder, reject_lines, seed_run  # noqa: F401
from test_odd_records import deadline, make_shape, outcome, snapshot  # noqa: F401
from test_veo_record import OFF, film_fixture  # noqa: F401

import config


# (a) An odd ai_video record between runs, a refusal, the fix the refusal names (delete it), then a run with no
# flag. The person said off in run 1. D35: no record means on by default, so the refusal says so (finding A).
@pytest.mark.parametrize("shape", ["folder", "dangling", "loop", "fifo", "nonutf8"])
def test_a_the_odd_ai_video_record_is_refused_with_what_deleting_does_and_after_deleting_it_the_default_is_on(
        film, capsys, shape):
    film.run("--no-ai-video")
    assert film.record() == OFF and film.veos == []
    path = film.work / config.VEO_FILE
    path.unlink()  # run 1's record; the odd shape appears in its place between the runs
    make_shape(path, shape, OFF)

    with deadline(), pytest.raises(SystemExit) as stop:
        film.run()
    assert stop.value.code == 2 and film.veos == []
    refusal = capsys.readouterr().err
    # The refusal must not read as "delete it and carry on": a build with no record is on by default (D35), so it
    # says what to write, and what deleting alone does (P1-20 fix 1, finding A).
    assert "write `off` (or `on`)" in refusal and "no record is on by default" in refusal, refusal

    with deadline(), pytest.raises(SystemExit) as stop:
        film.run("--estimate")
    assert stop.value.code == 2 and film.veos == []

    if path.is_dir() and not path.is_symlink():
        path.rmdir()
    else:
        path.unlink()
    with deadline():
        film.run()

    # D35's documented behaviour, pinned: with no record the default applies, and the default is on. The person
    # was told so by the refusal, which is the fix; the record is not kept a second time (that copy could have the
    # same odd shapes).
    assert len(film.veos) == 2, "no record: Veo is on by default (D35)"


# (b) Run 1 writes style, ai_video and seed through links into another build (records and a folder). Run 2 writes
# them again, with the links back in place. Invariant: nothing outside this build's own records changes.
def test_b_a_record_write_through_links_to_another_build_or_a_folder_changes_nothing_outside_its_build(
        folder, monkeypatch, calls, build, capsys):
    other = build.parent / "other"
    other.mkdir(parents=True)
    (other / "style").write_text("calm\n", encoding="utf-8")
    (other / "ai_video").write_text("on\n", encoding="utf-8")
    (other / "seed").write_text(str(folder.resolve()), encoding="utf-8")
    (other / "notes.txt").write_text("another build's", encoding="utf-8")
    before = snapshot(other)

    def link_records(names):
        build.mkdir(parents=True, exist_ok=True)
        targets = {"style": other / "style", "ai_video": other / "ai_video", "seed": other}
        for name in names:
            if os.path.lexists(build / name):
                (build / name).unlink()
            (build / name).symlink_to(targets[name])

    link_records(["style", "ai_video"])
    seed_run(monkeypatch, folder, "--script-only", "--no-ai-video", "--style", "flat")
    assert snapshot(other) == before, "run 1 changed another build"
    assert not (build / "style").is_symlink() and (build / "style").read_text().strip() == "flat"
    assert not (build / "ai_video").is_symlink() and (build / "ai_video").read_text() == "off\n"

    link_records(["style", "ai_video", "seed"])  # a link to another build's folder, where the seed record is
    capsys.readouterr()
    with deadline():
        seed_run(monkeypatch, folder, "--script-only", "--no-ai-video", "--style", "flat")

    assert snapshot(other) == before, "run 2 wrote through a link into another build"
    assert "Traceback" not in capsys.readouterr().err
    for name in ("style", "ai_video", "seed"):
        assert not (build / name).is_symlink(), f"{name} is still a link after the write"
    assert (build / "seed").read_text() == str(folder.resolve())
    assert (build / "ai_video").read_text() == "off\n" and (build / "style").read_text().strip() == "flat"


# (c) A run that said --no-ai-video stops at a folder at seed, after it has written ai_video and style (a crash
# between two writes). The person deletes the folder, the rerun goes on normally, and the off survives it.
def test_c_a_refused_run_that_said_no_ai_video_then_the_fix_goes_on_normally_and_stays_off(
        folder, monkeypatch, calls, build, capsys):
    build.mkdir(parents=True)
    (build / "seed").mkdir()

    with deadline(), pytest.raises(SystemExit) as stop:
        seed_run(monkeypatch, folder, "--script-only", "--no-ai-video")
    assert stop.value.code == 1
    assert capsys.readouterr().err.strip() == f"{build / 'seed'} is a folder, not a file; delete it, then rerun"
    assert outcome(build).startswith("stopped at script: RecordInTheWay")
    assert (build / "ai_video").read_text() == "off\n" and calls == []

    (build / "seed").rmdir()
    capsys.readouterr()
    with deadline():
        seed_run(monkeypatch, folder, "--estimate")
    assert "• ai video: off (recorded in the build)" in capsys.readouterr().out

    with deadline():
        seed_run(monkeypatch, folder)
    out = capsys.readouterr().out
    assert "Traceback" not in out and reject_lines(out) == []
    assert (build / "seed").read_text() == str(folder.resolve())
    assert (build / "script.json").exists() and calls == []
    assert (build / "ai_video").read_text() == "off\n"
    assert not any(p.name.startswith(("seed.partial", "ai_video.partial")) for p in build.iterdir())
