"""P1-23: the odd shapes of `brief.key` and the kept `brief.md` (D23). A dangling link at brief.key used to read
as "no brief": a rerun went on briefless and stamped "none", so the brief's Sources dropped out of the description.
A folder or non-UTF-8 text gave a traceback, a FIFO a hang.

The cells below follow the spec's state table (rows 1-14) and the design check's E1-E8. S = build/<slug>/brief.key,
B = build/<slug>/brief.md. Every test that could block on a FIFO runs under `deadline` (4 s)."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from pilot_world import pilot_fixture, world_fixture  # noqa: F401
from test_brief import (  # noqa: F401
    BRIEF,
    brief_file,
    build,
    calls,
    folder,
    reject_lines,
    rerun,
    run_cli,
    seed_run,
)
from test_odd_records import deadline, fifo, make_shape, snapshot

import config
import metadata
import pipeline
from scripts import make_pilot
from utils import brief_key, kept_brief

FIXTURES = (build, calls, folder, pilot_fixture, world_fixture)  # imported for pytest; naming them keeps ruff from F811

ROOT = Path(__file__).resolve().parent.parent
ODD = ["folder", "dangling", "loop", "link_to_folder", "fifo", "nonutf8"]
ODD_WHAT = {"folder": "is a folder", "dangling": "is a link to nothing", "loop": "is a link to nothing",
            "link_to_folder": "is a link to a folder", "fifo": "is not a file", "nonutf8": "cannot be read"}
NAMES = {"S": config.BRIEF_KEY_FILE, "B": config.BRIEF_FILE}
S_WAY = "then write the brief's key into a new file at {path}: python -c"
B_WAY = "then rerun with --brief <the topic's brief.md>"


def briefed(tmp_path, monkeypatch):
    """A build whose script was written with BRIEF (script only: nothing paid)."""
    run_cli(monkeypatch, "topic", "--brief", brief_file(tmp_path, BRIEF), "--script-only")


def damage(build, which, shape):
    path = build / NAMES[which]
    path.unlink()
    make_shape(path, shape, brief_key(BRIEF) if which == "S" else BRIEF)


def usage_error(capsys, *argv, monkeypatch):
    """Run main with `argv`; it must exit 2 under the deadline. The last stderr line."""
    with deadline(), pytest.raises(SystemExit) as stop:
        run_cli(monkeypatch, "topic", *argv)
    assert stop.value.code == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert "Traceback" not in "\n".join(err)
    return err[-1]


def way_out_is_right(which, shape, message, path):
    assert str(path) in message and ODD_WHAT[shape] in message and "fix or delete the file" not in message
    if shape == "link_to_folder":
        assert "delete the link, not the folder" in message
    if which == "S":
        assert S_WAY.format(path=path) in message and "counts as written without a brief" in message
        assert "from utils import brief_key" in message
    else:
        assert B_WAY in message


# --- rows 3-6, 8, 9 and E4: a rerun with the build's own S or B in an odd shape --------------------------------------

@pytest.mark.parametrize("estimate", [False, True], ids=["run", "estimate"])
@pytest.mark.parametrize("shape", ODD)
@pytest.mark.parametrize("which", ["S", "B"])
def test_a_rerun_with_an_odd_brief_key_or_brief_md_is_one_line_and_exit_2_and_writes_nothing(
        tmp_path, monkeypatch, calls, build, capsys, which, shape, estimate):
    briefed(tmp_path, monkeypatch)
    damage(build, which, shape)
    before, n = snapshot(build), len(calls)
    capsys.readouterr()

    last = usage_error(capsys, "--script-only", *(["--estimate"] if estimate else []), monkeypatch=monkeypatch)

    way_out_is_right(which, shape, last, build / NAMES[which])
    assert snapshot(build) == before, "nothing written: no 'none' stamp, no kept brief replaced"
    assert len(calls) == n


@pytest.mark.parametrize("flag", ["--brief-kept", "--brief-topic"])
@pytest.mark.parametrize("which", ["S", "B"])
def test_the_early_check_runs_whatever_brief_is_given_and_before_the_brief_is_opened(
        tmp_path, monkeypatch, calls, build, capsys, which, flag):
    """E3, E4: `--brief <work>/brief.md` with a FIFO at B hangs on args.brief.read_text (today)."""
    briefed(tmp_path, monkeypatch)
    damage(build, which, "fifo" if os.name == "posix" else "folder")
    given = str(build / "brief.md") if flag == "--brief-kept" else str(tmp_path / "brief.md")
    capsys.readouterr()

    last = usage_error(capsys, "--script-only", "--brief", given, monkeypatch=monkeypatch)

    assert str(build / NAMES[which]) in last


@pytest.mark.parametrize("shape", ODD)
@pytest.mark.parametrize("which", ["S", "B"])
def test_a_first_run_with_an_odd_brief_key_or_brief_md_buys_nothing(
        tmp_path, monkeypatch, calls, build, capsys, which, shape):
    """E4: today 5 Claude calls, then a traceback at keep_brief, or a hang. The script has not started: the early
    check does not wait for it."""
    make_shape(build / NAMES[which], shape, brief_key(BRIEF) if which == "S" else BRIEF)
    before = snapshot(build)

    last = usage_error(capsys, "--brief", brief_file(tmp_path, BRIEF), "--script-only", monkeypatch=monkeypatch)

    way_out_is_right(which, shape, last, build / NAMES[which])
    assert calls == [] and snapshot(build) == before
    assert not (build / "run_report.md").exists()


def test_the_way_out_is_not_a_plain_delete(tmp_path, monkeypatch, calls, build, capsys):
    """Deleting S alone makes a rerun go on unbriefed: the line must say what to write instead."""
    briefed(tmp_path, monkeypatch)
    damage(build, "S", "dangling")
    last = usage_error(capsys, "--script-only", monkeypatch=monkeypatch)
    assert last.count("delete it") == 1 and "brief_key" in last and "fix or delete" not in last


# --- row 7: a link to a valid file is read through, and replaced at the next write -----------------------------------

def test_a_link_to_a_valid_stamp_and_brief_is_read_through_and_replaced_by_regular_files(
        tmp_path, monkeypatch, calls, build, capsys):
    briefed(tmp_path, monkeypatch)
    other = tmp_path / "other-build"
    other.mkdir()
    for name in (config.BRIEF_FILE, config.BRIEF_KEY_FILE):
        (other / name).write_bytes((build / name).read_bytes())
        (build / name).unlink()
        (build / name).symlink_to(other / name)
    n = len(calls)
    capsys.readouterr()

    with deadline():
        rerun(monkeypatch)

    assert "• brief: using the one this script was written with" in capsys.readouterr().out
    assert len(calls) == n, "read through: the kept brief was found, nothing was rewritten"
    for name in (config.BRIEF_FILE, config.BRIEF_KEY_FILE):
        assert not (build / name).is_symlink(), "replaced by a regular file (C1, P1-20)"
    assert (build / config.BRIEF_KEY_FILE).read_text() == brief_key(BRIEF)
    (other / config.BRIEF_KEY_FILE).write_text("0123456789abcdef")  # the other build's stamp changes
    assert pipeline._recorded_brief(build) == brief_key(BRIEF), "and this build's does not"
    assert kept_brief(build) == BRIEF


# --- rows 1, 2, 10, 11: the sequences of real runs ------------------------------------------------------------------

def run_the_way_out(message):
    """Follow the person's advice: the `python -c "..." > file` command the line prints, run in a shell."""
    found = re.search(r'python -c ".*?" > [^;\s]+', message)
    assert found, message
    command = found.group(0).replace("python -c", f'"{sys.executable}" -c', 1)
    done = subprocess.run(command, shell=True, cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("shape", ["dangling", "loop", "folder", "nonutf8"])
def test_row_10_following_the_way_out_of_an_odd_brief_key_goes_on_briefed_with_no_none_stamp(
        tmp_path, monkeypatch, calls, build, capsys, shape):
    briefed(tmp_path, monkeypatch)
    damage(build, "S", shape)
    last = usage_error(capsys, "--script-only", monkeypatch=monkeypatch)
    n = len(calls)

    if shape == "folder":
        (build / config.BRIEF_KEY_FILE).rmdir()
    else:
        (build / config.BRIEF_KEY_FILE).unlink()
    run_the_way_out(last)
    assert (build / config.BRIEF_KEY_FILE).read_text() == brief_key(BRIEF)
    capsys.readouterr()

    rerun(monkeypatch)

    out = capsys.readouterr().out
    assert "using the one this script was written with" in out and len(calls) == n
    assert (build / config.BRIEF_KEY_FILE).read_text() == brief_key(BRIEF), "no 'none' was stamped"
    assert metadata.brief_sources(build).startswith("- "), "the Sources are still in the description"


@pytest.mark.parametrize("flags", [(), ("--estimate",), ("--brief", "KEPT"), ("--brief", "TOPIC")],
                         ids=["rerun", "estimate", "kept-brief", "topic-brief"])
def test_row_11_a_brief_md_without_its_stamp_is_refused_with_the_two_ways_out(
        tmp_path, monkeypatch, calls, build, capsys, flags):
    """E1: deleting S and rerunning is what row 10 used to advise, and it stamped "none". The kept brief with no stamp
    is refused, whatever --brief is."""
    briefed(tmp_path, monkeypatch)
    (build / config.BRIEF_KEY_FILE).unlink()
    argv = [str(build / "brief.md") if f == "KEPT" else str(tmp_path / "brief.md") if f == "TOPIC" else f for f in flags]
    before, n = snapshot(build), len(calls)
    capsys.readouterr()

    last = usage_error(capsys, "--script-only", *argv, monkeypatch=monkeypatch)

    assert str(build / "brief.md") in last and "brief.key is not" in last
    assert "restore the stamp: python -c" in last and f"> {build / 'brief.key'}" in last
    assert "or, if the script really was written without a brief, delete brief.md" in last
    assert snapshot(build) == before and len(calls) == n, "no 'none' stamp, nothing called"


def test_row_11_each_way_out_works(tmp_path, monkeypatch, calls, build, capsys):
    briefed(tmp_path, monkeypatch)
    (build / config.BRIEF_KEY_FILE).unlink()
    last = usage_error(capsys, "--script-only", monkeypatch=monkeypatch)
    n = len(calls)

    run_the_way_out(last)  # the first: restore the stamp
    capsys.readouterr()
    rerun(monkeypatch)
    assert "using the one this script was written with" in capsys.readouterr().out
    assert (build / config.BRIEF_KEY_FILE).read_text() == brief_key(BRIEF) and len(calls) == n

    (build / config.BRIEF_KEY_FILE).unlink()  # the second: the script really was written without one
    (build / config.BRIEF_FILE).unlink()
    rerun(monkeypatch)
    assert (build / config.BRIEF_KEY_FILE).read_text() == "none" and len(calls) == n


def test_row_1_a_build_with_neither_file_counts_as_written_without_a_brief(tmp_path, monkeypatch, calls, build):
    """D23 unchanged for builds from before briefs: no brief.key, no brief.md, a started script. The rerun goes on."""
    run_cli(monkeypatch, "topic", "--script-only")
    (build / config.BRIEF_KEY_FILE).unlink()
    n = len(calls)

    rerun(monkeypatch)
    rerun(monkeypatch, "--estimate")

    assert len(calls) == n and (build / config.BRIEF_KEY_FILE).read_text() == "none"


def test_row_2_a_stamp_that_matches_the_kept_brief_is_used(tmp_path, monkeypatch, calls, build, capsys):
    briefed(tmp_path, monkeypatch)
    n = len(calls)
    capsys.readouterr()
    rerun(monkeypatch)
    assert "using the one this script was written with" in capsys.readouterr().out and len(calls) == n


def test_a_stamp_with_no_brief_md_is_the_old_refusal_not_the_new_one(tmp_path, monkeypatch, calls, build):
    """S there, B gone: the script was written with a brief this run no longer has: D23's own refusal, as before."""
    briefed(tmp_path, monkeypatch)
    (build / config.BRIEF_FILE).unlink()
    with pytest.raises(RuntimeError, match="written with a brief; this run has none"):
        rerun(monkeypatch)


def test_a_record_that_turns_odd_after_the_early_check_is_one_line_and_exit_1(
        tmp_path, monkeypatch, calls, build, capsys):
    briefed(tmp_path, monkeypatch)
    damage(build, "S", "folder")
    monkeypatch.setattr(pipeline, "_check_brief_records", lambda work: None)  # as if it had been fine a moment ago
    capsys.readouterr()

    with deadline(), pytest.raises(SystemExit) as stop:
        rerun(monkeypatch)

    assert stop.value.code == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and str(build / config.BRIEF_KEY_FILE) in err[0]


# --- rows 12 and 7: the writers ---------------------------------------------------------------------------------------

WRITERS = {"S": lambda work: pipeline._stamp_brief(work, BRIEF), "B": lambda work: pipeline.keep_brief(BRIEF, work)}


@pytest.mark.parametrize("shape", ["folder", "fifo"])
@pytest.mark.parametrize("which", ["S", "B"])
def test_row_12_a_writer_refuses_a_folder_or_a_pipe_in_the_way_in_one_line(tmp_path, which, shape):
    work = tmp_path / "x"
    make_shape(work / NAMES[which], shape, "x")
    before = snapshot(work)

    with deadline(), pytest.raises(pipeline.RecordInTheWay) as e:
        WRITERS[which](work)

    assert str(work / NAMES[which]) in str(e.value) and "\n" not in str(e.value)
    assert snapshot(work) == before


def test_the_stamp_writer_refuses_before_the_conflict_check_reads_the_folder(tmp_path):
    work = tmp_path / "x"
    make_shape(work / "brief.key", "folder", "x")
    (work / "outline.json").write_text("{}")  # started: _brief_conflict would read S
    with pytest.raises(pipeline.RecordInTheWay):
        pipeline._stamp_brief(work, BRIEF)


@pytest.mark.parametrize("target_says", ["same", "other"])
@pytest.mark.parametrize("which", ["S", "B"])
def test_a_link_at_the_stamp_or_the_kept_brief_is_replaced_and_its_target_never_touched(tmp_path, which, target_says):
    work = tmp_path / "x"
    work.mkdir()
    right = brief_key(BRIEF) if which == "S" else BRIEF
    target = tmp_path / "other-build" / NAMES[which]
    target.parent.mkdir()
    target.write_text(right if target_says == "same" else "something else")
    (work / NAMES[which]).symlink_to(target)

    with deadline():
        WRITERS[which](work)

    assert not (work / NAMES[which]).is_symlink() and (work / NAMES[which]).read_text() == right
    assert target.read_text() == (right if target_says == "same" else "something else")


@pytest.mark.parametrize("shape", ["dangling", "link_to_folder"])
def test_the_stamp_writer_is_never_silent_about_a_link_the_reader_refuses(tmp_path, shape):
    work = tmp_path / "x"
    make_shape(work / "brief.key", shape, "x")
    with pytest.raises(ValueError):
        pipeline._stamp_brief(work, BRIEF)
    assert not (work / "brief.key").is_dir() or (work / "brief.key").is_symlink()


# --- row 13 and E6: the other readers of the kept brief ---------------------------------------------------------------

@pytest.mark.parametrize("shape", ODD)
@pytest.mark.parametrize("which", ["S", "B"])
def test_kept_brief_says_none_for_an_odd_file_and_never_blocks_or_raises(tmp_path, which, shape):
    work = tmp_path / "x"
    (work).mkdir()
    (work / "brief.md").write_text(BRIEF)
    (work / "brief.key").write_text(brief_key(BRIEF))
    assert kept_brief(work) == BRIEF
    damage(work, which, shape)

    with deadline():
        assert kept_brief(work) is None


def test_kept_brief_reads_a_brief_with_a_byte_order_mark_and_a_link_to_a_valid_file(tmp_path):
    work = tmp_path / "x"
    work.mkdir()
    (work / "brief.md").write_bytes(b"\xef\xbb\xbf" + BRIEF.encode())
    (tmp_path / "key").write_text(brief_key(BRIEF) + "\n")
    (work / "brief.key").symlink_to(tmp_path / "key")
    assert kept_brief(work) == BRIEF


@pytest.mark.parametrize("shape", ODD)
@pytest.mark.parametrize("which", ["S", "B"])
def test_e6_the_description_step_prints_one_line_and_never_raises_when_a_file_turns_odd(
        tmp_path, monkeypatch, calls, build, capsys, which, shape):
    """metadata.brief_sources runs after the paid render: if S or B turned odd meanwhile it must not cost the run."""
    briefed(tmp_path, monkeypatch)
    damage(build, which, shape)
    capsys.readouterr()

    with deadline():
        assert metadata.brief_sources(build) == ""

    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) <= 1 and all("leaving Sources out" in x for x in lines)
    # a link to nothing or a loop at B is "no brief kept": `exists()` is False, no line
    assert len(lines) == (0 if which == "B" and shape in ("dangling", "loop") else 1)


# --- row 13 and E7: make_pilot ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("shape", ODD)
@pytest.mark.parametrize("which", ["S", "B"])
def test_row_13_copy_refuses_a_pilot_whose_brief_cannot_be_read_and_says_so(pilot, capsys, which, shape):
    path = pilot.work / NAMES[which]
    path.unlink()
    make_shape(path, shape, "x")

    with deadline():
        code = make_pilot.main(["copy", "pilot demo", "the film"])

    err = capsys.readouterr().err
    assert code == 2 and "can't be read (" in err and NAMES[which] in err and "holds no brief" not in err
    assert "Traceback" not in err and not pilot.film.exists()


@pytest.mark.parametrize("shape", ODD)
@pytest.mark.parametrize("which", ["S", "B"])
def test_row_13_the_rerun_command_takes_the_seed_form_and_nothing_blocks(pilot, which, shape):
    path = pilot.work / NAMES[which]
    path.unlink()
    make_shape(path, shape, "x")
    (pilot.work / "script.json").write_text("{}")
    with deadline():
        clause = make_pilot.rerun_clause("pilot demo", pilot.work, "flat")
    assert clause.startswith("the pilot command that `make` printed")


@pytest.mark.parametrize("which", ["S", "B"])
def test_e7_a_note_says_why_the_made_with_check_was_skipped_when_from_is_given(pilot, capsys, which):
    (pilot.work / NAMES[which]).unlink()
    make_shape(pilot.work / NAMES[which], "folder", "x")

    code = make_pilot.main(["copy", "pilot demo", "the film", "--from", str(pilot.src)])

    out = capsys.readouterr().out
    assert code == 0, out
    assert "can't be read (" in out and NAMES[which] in out


def test_e7_no_brief_at_all_and_a_stamp_for_another_brief_keep_the_old_wording(pilot, capsys):
    (pilot.work / "brief.md").unlink()
    (pilot.work / "brief.key").unlink()
    assert make_pilot.main(["copy", "pilot demo", "the film"]) == 2
    assert "holds no brief" in capsys.readouterr().err
    (pilot.work / "brief.md").write_text(BRIEF)
    (pilot.work / "brief.key").write_text("0123456789abcdef")
    assert make_pilot.main(["copy", "pilot demo", "the film"]) == 2
    err = capsys.readouterr().err
    assert "holds no brief" in err and "can't be read" not in err


# --- row 14 and E5: a seed folder's brief.key and brief.md -------------------------------------------------------------

SEED_ODD = ODD


@pytest.mark.parametrize("shape", SEED_ODD)
def test_row_14_an_odd_seed_brief_key_is_one_line_on_a_brief_run(folder, monkeypatch, calls, build, capsys, shape):
    (folder / "brief.key").unlink()
    make_shape(folder / "brief.key", shape, "x")

    last = usage_error(capsys, "--brief", str(folder / "brief.md"), "--script-only", monkeypatch=monkeypatch)

    assert last.startswith("pipeline.py: error: --brief: the script in ") and "different version of its brief" in last
    assert "brief.key cannot be read: it " in last or shape in ("dangling",)
    assert "\n" not in last and calls == []
    if shape == "dangling":
        assert "brief.key is missing" in last
    else:
        assert f"into a new file at {folder / 'brief.key'}" in last


@pytest.mark.parametrize("shape", SEED_ODD)
def test_row_14_an_odd_seed_brief_key_is_a_reject_line_on_a_rerun(folder, monkeypatch, calls, build, capsys, shape):
    seed_run(monkeypatch, folder)
    (folder / "brief.key").unlink()
    make_shape(folder / "brief.key", shape, "x")
    for name in ("chapter_02.json", "script.json", "script.meta.json"):
        (build / name).unlink()
    n = len(calls)
    capsys.readouterr()

    with deadline():
        rerun(monkeypatch)

    assert len(reject_lines(capsys.readouterr().out)) == 1
    assert [c[0] for c in calls[n:]] == ["chapter", "review"], "the writer filled the gap"


@fifo
def test_e5_a_pipe_for_the_seed_folders_brief_md_is_a_reject_line_not_a_hang(folder, monkeypatch, calls, build, capsys):
    seed_run(monkeypatch, folder)
    (folder / "brief.md").unlink()
    os.mkfifo(folder / "brief.md")
    for name in ("chapter_02.json", "script.json", "script.meta.json"):
        (build / name).unlink()
    capsys.readouterr()

    with deadline():
        rerun(monkeypatch)

    assert len(reject_lines(capsys.readouterr().out)) == 1
