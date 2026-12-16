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
from pilot_world import BRIEF as PILOT_BRIEF
from pilot_world import pilot_fixture, world_fixture  # noqa: F401
from test_brief import (  # noqa: F401
    BRIEF,
    OTHER_BRIEF,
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
from agents import script_agent
from scripts import make_pilot
from utils import brief_key, kept_brief

FIXTURES = (build, calls, folder, pilot_fixture, world_fixture)  # imported for pytest; naming them keeps ruff from F811

ROOT = Path(__file__).resolve().parent.parent
ODD = ["folder", "dangling", "loop", "link_to_folder", "fifo", "nonutf8"]
ODD_WHAT = {"folder": "is a folder", "dangling": "is a link to nothing", "loop": "is a link to nothing",
            "link_to_folder": "is a link to a folder", "fifo": "is not a file", "nonutf8": "cannot be read"}
NAMES = {"S": config.BRIEF_KEY_FILE, "B": config.BRIEF_FILE}
S_WAY = "then write the brief's key into a new file at {path} "
B_WAY = "then rerun with --brief <the topic's brief.md>"


def briefed(tmp_path, monkeypatch):
    """A build whose script was written with BRIEF (script only: nothing paid)."""
    run_cli(monkeypatch, "topic", "--brief", brief_file(tmp_path, BRIEF), "--script-only")


def damage(build, which, shape):
    path = build / NAMES[which]
    path.unlink()
    make_shape(path, shape, brief_key(BRIEF) if which == "S" else BRIEF)


def usage_error(capsys, *argv, monkeypatch):
    """Run main with `argv`; it must exit 2 under the deadline. The whole message after "error: " (P1-23 fix 1: a way
    out that holds a command ends with it, alone on its last line; `last_line` is that line)."""
    with deadline(), pytest.raises(SystemExit) as stop:
        run_cli(monkeypatch, "topic", *argv)
    assert stop.value.code == 2
    err = capsys.readouterr().err
    assert "Traceback" not in err
    return err.split("pipeline.py: error: ", 1)[1].strip()


def last_line(message):
    return message.splitlines()[-1]


def way_out_is_right(which, shape, message, path):
    assert str(path) in message and ODD_WHAT[shape] in message and "fix or delete the file" not in message
    if shape == "link_to_folder":
        assert "delete the link, not the folder" in message
    if which == "S":
        assert S_WAY.format(path=path) in message and "counts as written without a brief" in message
        assert "the last run's Brief line in run_report.md" in message
        assert last_line(message).startswith("python -c ") and last_line(message).endswith(f"> {path}")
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
    assert last.count("delete it") == 1 and "brief_key" in last_line(last) and "fix or delete" not in last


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

def run_the_way_out(message, cwd=ROOT):
    """Follow the person's advice literally: paste the message's LAST line (the command, alone on it) into a shell, from
    the project folder (A9 addendum 2: the printed text is run, not read)."""
    command = last_line(message).replace("python -c", f"'{sys.executable}' -c", 1)
    assert command.startswith(f"'{sys.executable}' -c "), message
    done = subprocess.run(command, shell=True, cwd=cwd, capture_output=True, text=True, timeout=60,
                          env={**os.environ, "PYTHONPATH": str(ROOT)})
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


@pytest.mark.parametrize("started", [True, False], ids=["script-started", "no-script-yet"])
@pytest.mark.parametrize("flags", [(), ("--estimate",), ("--brief", "KEPT"), ("--brief", "TOPIC")],
                         ids=["rerun", "estimate", "kept-brief", "topic-brief"])
def test_row_5_a_brief_md_without_its_stamp_is_refused_whether_or_not_a_script_exists_with_one_way_out(
        tmp_path, monkeypatch, calls, build, capsys, flags, started):
    """E1 (P1-23), fix 1 item 3: deleting S and rerunning is what row 10 used to advise, and it stamped "none". The kept
    brief with no stamp is refused, whatever --brief is, script or no script. One way out: restore the stamp, and check
    run_report.md's Brief line. The 'delete brief.md' way out (it dropped a real brief) is gone."""
    briefed(tmp_path, monkeypatch)
    (build / config.BRIEF_KEY_FILE).unlink()
    if not started:
        drop_script(build)
    argv = [str(build / "brief.md") if f == "KEPT" else str(tmp_path / "brief.md") if f == "TOPIC" else f for f in flags]
    before, n = snapshot(build), len(calls)
    report = (build / "run_report.md").read_text()
    capsys.readouterr()

    message = usage_error(capsys, "--script-only", *argv, monkeypatch=monkeypatch)

    assert str(build / "brief.md") in message and "brief.key is not" in message
    assert f"key {brief_key(BRIEF)}" in message and "the last run's Brief line in run_report.md" in message
    assert last_line(message).startswith("python -c ") and last_line(message).endswith(f"> {build / 'brief.key'}")
    assert "delete brief.md" not in message and "really was written without a brief" not in message
    assert snapshot(build) == before and len(calls) == n, "no 'none' stamp, nothing called"
    assert (build / "run_report.md").read_text() == report, "the last real run's Brief line survives"


def test_row_5_the_restore_works_and_the_rerun_goes_on_briefed(tmp_path, monkeypatch, calls, build, capsys):
    briefed(tmp_path, monkeypatch)
    (build / config.BRIEF_KEY_FILE).unlink()
    message = usage_error(capsys, "--script-only", monkeypatch=monkeypatch)
    n = len(calls)

    run_the_way_out(message)
    capsys.readouterr()
    rerun(monkeypatch)

    assert "using the one this script was written with" in capsys.readouterr().out
    assert (build / config.BRIEF_KEY_FILE).read_text() == brief_key(BRIEF) and len(calls) == n


def drop_script(build):
    for path in [build / "outline.json", build / "script.json", build / "script.meta.json", *build.glob("chapter_*.json")]:
        path.unlink(missing_ok=True)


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


@pytest.mark.parametrize("estimate", [False, True], ids=["run", "estimate"])
@pytest.mark.parametrize("started", [True, False], ids=["script-started", "no-script-yet"])
def test_rows_1_and_6_a_stamped_build_with_no_brief_md_is_refused_early_and_leaves_the_run_report(
        tmp_path, monkeypatch, calls, build, capsys, started, estimate):
    """Row 6: the person deletes brief.md on a briefed build (the old second way out). Row 1: the crash in the outline
    call leaves the same: S = key, no brief.md, no script. Both: exit 2, before anything is made, no run report written
    (its Brief line is the evidence), and only a not-yet-written script may be written without the brief."""
    briefed(tmp_path, monkeypatch)
    (build / config.BRIEF_FILE).unlink()
    if not started:
        drop_script(build)
    before, n = snapshot(build), len(calls)
    capsys.readouterr()

    message = usage_error(capsys, "--script-only", *(["--estimate"] if estimate else []), monkeypatch=monkeypatch)

    assert f"stamped with a brief (key {brief_key(BRIEF)}), but its brief.md is missing; " in message
    assert "rerun with --brief <the topic's brief.md>" in message
    assert ("delete brief.key" in message) is (not started), "only before a script exists is going briefless truthful"
    assert snapshot(build) == before and len(calls) == n and "\n" not in message


def test_a_record_that_turns_odd_after_the_early_check_is_one_line_and_exit_1(
        tmp_path, monkeypatch, calls, build, capsys):
    briefed(tmp_path, monkeypatch)
    damage(build, "S", "folder")
    monkeypatch.setattr(pipeline, "_check_brief_records", lambda work: None)  # as if it had been fine a moment ago
    monkeypatch.setattr(pipeline, "_stamped_without_its_brief", lambda work: None)  # (and a moment after that)
    capsys.readouterr()

    with deadline(), pytest.raises(SystemExit) as stop:
        rerun(monkeypatch)

    assert stop.value.code == 1
    err = capsys.readouterr().err.strip().splitlines()
    assert str(build / config.BRIEF_KEY_FILE) in err[0] and err[-1].startswith("python -c ")
    assert "Traceback" not in "\n".join(err)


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

    assert last.startswith("--brief: the script in ") and "different version of its brief" in last
    assert calls == []
    if shape == "dangling":
        assert "brief.key is missing" in last and "\n" not in last
    else:
        assert "brief.key cannot be read: it " in last
        assert "re-review the chapters, then delete it and write the key into a new file at " in last  # W1
        assert f"at {folder / 'brief.key'}, from the project folder:" in last
        assert last_line(last).startswith("python -c ") and last_line(last).endswith(f"> {folder / 'brief.key'}")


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


# --- fix round 1: brief.md and brief.key agree by construction ---------------------------------------------------------

def test_row_2_a_stamped_build_with_its_brief_and_no_script_goes_on_briefed(tmp_path, monkeypatch, calls, build, capsys):
    """S = K, B = brief(K), no script (stopped before the outline ran): the rerun without --brief takes the kept brief
    (it used to stamp "none" and write the outline without it)."""
    briefed(tmp_path, monkeypatch)
    drop_script(build)
    n = len(calls)
    capsys.readouterr()

    rerun(monkeypatch)

    assert f"• brief: using the one this script was written with ({build / 'brief.md'})" in capsys.readouterr().out
    assert calls[n][0] == "outline" and all(c[2].startswith("Research brief") for c in calls[n:])
    assert (build / config.BRIEF_KEY_FILE).read_text() == brief_key(BRIEF)


def test_row_10_the_brief_is_kept_at_the_stamp_not_after_the_whole_script(tmp_path, monkeypatch, calls, build):
    """A crash in the outline call (the first paid call) leaves the stamp AND the brief."""
    fake = script_agent.structured

    def dies(system, prompt, tool, schema, max_tokens=8000):
        if tool == "outline":
            raise RuntimeError("crash")
        return fake(system, prompt, tool, schema, max_tokens)

    monkeypatch.setattr(script_agent, "structured", dies)
    with pytest.raises(RuntimeError, match="crash"):
        run_cli(monkeypatch, "topic", "--brief", brief_file(tmp_path, BRIEF), "--script-only")

    assert (build / "brief.md").read_text() == BRIEF and (build / "brief.key").read_text() == brief_key(BRIEF)


def test_e1_a_brief_run_on_a_stamped_build_with_no_brief_md_keeps_it_before_a_crash(tmp_path, monkeypatch, calls, build):
    """S = K, B absent (the one-write window, or a hand deletion), then `--brief <the same brief>` and a crash in the
    outline call: brief.md is back. Without this the next rerun would be refused again."""
    briefed(tmp_path, monkeypatch)
    drop_script(build)
    (build / "brief.md").unlink()
    fake = script_agent.structured

    def dies(system, prompt, tool, schema, max_tokens=8000):
        if tool == "outline":
            raise RuntimeError("crash")
        return fake(system, prompt, tool, schema, max_tokens)

    monkeypatch.setattr(script_agent, "structured", dies)
    with pytest.raises(RuntimeError, match="crash"):
        run_cli(monkeypatch, "topic", "--brief", brief_file(tmp_path, BRIEF), "--script-only")

    assert (build / "brief.md").read_text() == BRIEF


def test_row_3_a_restamp_replaces_the_kept_brief_so_a_stale_one_never_survives(tmp_path, monkeypatch, calls, build):
    briefed(tmp_path, monkeypatch)
    drop_script(build)  # the way the conflict refusal says: write it again with another brief

    run_cli(monkeypatch, "topic", "--brief", brief_file(tmp_path, OTHER_BRIEF, "other.md"), "--script-only")

    assert (build / "brief.md").read_text() == OTHER_BRIEF and (build / "brief.key").read_text() == brief_key(OTHER_BRIEF)


@pytest.mark.parametrize("plain_link", [False, True], ids=["file", "link"])
def test_row_3_a_restamp_with_no_brief_leaves_no_brief_md_and_removes_a_link_without_following_it(
        tmp_path, plain_link):
    work = tmp_path / "x"
    work.mkdir()
    (tmp_path / "elsewhere.md").write_text(BRIEF)
    if plain_link:
        (work / "brief.md").symlink_to(tmp_path / "elsewhere.md")
    else:
        (work / "brief.md").write_text(BRIEF)

    pipeline._stamp_brief(work, None)

    assert not os.path.lexists(work / "brief.md") and (work / "brief.key").read_text() == "none"
    assert (tmp_path / "elsewhere.md").read_text() == BRIEF, "the link's target is untouched"


def test_e1_a_refused_restamp_leaves_the_stamp_and_the_kept_brief_unchanged(tmp_path, monkeypatch, calls, build):
    briefed(tmp_path, monkeypatch)
    before = {name: (build / name).read_bytes() for name in ("brief.key", "brief.md", "outline.json", "script.json")}

    with pytest.raises(RuntimeError, match="written with a different brief"):
        run_cli(monkeypatch, "topic", "--brief", brief_file(tmp_path, OTHER_BRIEF, "other.md"), "--script-only")

    assert {name: (build / name).read_bytes() for name in before} == before


def test_row_3_and_4_the_stale_brief_state_is_unreachable_after_a_ctrl_c_and_the_restore_is_consistent(
        tmp_path, monkeypatch, calls, build, capsys):
    """The reviewer's probe B, turned round: briefed with BRIEF, script deleted, rerun with OTHER_BRIEF and stopped after
    the outline. brief.md used to stay BRIEF (stale) next to S = key(OTHER); the restore command then blessed it and the
    chapters were written with the wrong brief. Now B is OTHER, so the restore writes the key of the right one."""
    briefed(tmp_path, monkeypatch)
    drop_script(build)
    real = script_agent.structured

    def stop_at_chapter(system, prompt, tool, schema, max_tokens=8000):
        if tool == "chapter":
            raise KeyboardInterrupt
        return real(system, prompt, tool, schema, max_tokens)

    monkeypatch.setattr(script_agent, "structured", stop_at_chapter)
    with pytest.raises(KeyboardInterrupt):
        run_cli(monkeypatch, "topic", "--brief", brief_file(tmp_path, OTHER_BRIEF, "other.md"), "--script-only")
    monkeypatch.setattr(script_agent, "structured", real)
    assert (build / "outline.json").exists()
    assert (build / "brief.key").read_text() == brief_key(OTHER_BRIEF)
    assert (build / "brief.md").read_text() == OTHER_BRIEF, "no stale brief"

    (build / "brief.key").unlink()
    capsys.readouterr()
    message = usage_error(capsys, "--script-only", monkeypatch=monkeypatch)
    run_the_way_out(message)
    n = len(calls)
    rerun(monkeypatch)

    chapters = [c for c in calls[n:] if c[0] == "chapter"]
    assert chapters and all("5 sigma" in c[2] and "4 sigma" not in c[2] for c in chapters)


@pytest.mark.parametrize("where", ["my builds", "my builds $x 'q", 'a"b `c`'])
def test_row_7_the_printed_command_run_as_printed_writes_the_key_under_any_folder_name(
        tmp_path, monkeypatch, calls, capsys, where):
    monkeypatch.setattr(config, "BUILD_DIR", str(tmp_path / where))
    build = Path(config.BUILD_DIR) / "topic"
    run_cli(monkeypatch, "topic", "--brief", brief_file(tmp_path, BRIEF), "--script-only")
    (build / "brief.key").unlink()
    capsys.readouterr()
    message = usage_error(capsys, "--script-only", monkeypatch=monkeypatch)
    assert len(message.splitlines()[-1].splitlines()) == 1

    run_the_way_out(message)

    assert (build / "brief.key").read_text() == brief_key(BRIEF)
    capsys.readouterr()
    rerun(monkeypatch)
    assert "using the one this script was written with" in capsys.readouterr().out


def test_the_command_is_last_and_alone_nothing_follows_it(tmp_path):
    for message in (str(pipeline._way_out(tmp_path / "brief.key", "is a folder, not a file")),):
        assert message.splitlines()[-1].startswith("python -c ") and message.endswith(f"> {tmp_path / 'brief.key'}")
        assert ";" not in message.splitlines()[-1].split("> ")[-1]


def test_row_8_a_brief_md_with_a_byte_order_mark_and_no_stamp_restores_the_key_kept_brief_computes(
        tmp_path, monkeypatch, calls, build, capsys):
    """A hand-placed B with a BOM: the command reads utf-8-sig, so the key is the one `kept_brief` computes."""
    build.mkdir(parents=True)
    (build / "brief.md").write_bytes(b"\xef\xbb\xbf" + BRIEF.encode())
    message = usage_error(capsys, "--script-only", monkeypatch=monkeypatch)

    run_the_way_out(message)

    assert (build / "brief.key").read_text() == brief_key(BRIEF)
    assert kept_brief(build) == BRIEF
    capsys.readouterr()
    rerun(monkeypatch)
    assert "using the one this script was written with" in capsys.readouterr().out


def test_row_8_a_seed_folder_with_a_byte_order_mark_brief_md_restores_a_key_the_seed_accepts(
        folder, monkeypatch, calls, build, capsys):
    """make_pilot keeps a seed brief's bytes, a BOM included: the command in `_load_seed`'s tail reads utf-8-sig too."""
    (folder / "brief.md").write_bytes(b"\xef\xbb\xbf" + BRIEF.encode())
    (folder / "brief.key").unlink()
    (folder / "brief.key").mkdir()
    message = usage_error(capsys, "--brief", str(folder / "brief.md"), "--script-only", monkeypatch=monkeypatch)
    assert "re-review the chapters" in message

    (folder / "brief.key").rmdir()
    run_the_way_out(message.split("--brief: ", 1)[1])

    assert (folder / "brief.key").read_text() == brief_key(BRIEF)
    seed_run(monkeypatch, folder)
    assert calls == [] and (build / "script.json").exists(), "the seed was accepted: no Claude call"


def test_e5_the_stamp_command_quotes_its_paths_for_a_shell_and_a_python_literal(tmp_path):
    odd = tmp_path / "my $HOME 'q' \"d\" `x` \\ dir"
    odd.mkdir()
    (odd / "brief.md").write_bytes(b"\xef\xbb\xbf" + BRIEF.encode())
    command = pipeline._stamp_command(odd / "brief.md", odd / "brief.key")
    assert "\n" not in command

    done = subprocess.run(command.replace("python -c", f"'{sys.executable}' -c", 1), shell=True, cwd=ROOT,
                          capture_output=True, text=True, timeout=60, env={**os.environ, "PYTHONPATH": str(ROOT)})

    assert done.returncode == 0, done.stderr
    assert (odd / "brief.key").read_text() == brief_key(BRIEF)
    assert sorted(p.name for p in odd.iterdir()) == ["brief.key", "brief.md"], "nothing written elsewhere"


def test_e3_the_conflict_advice_for_a_run_with_no_brief_deletes_the_stamp_and_the_kept_brief_too(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    (work / "outline.json").write_text("{}")
    (work / "brief.key").write_text(brief_key(BRIEF))
    (work / "brief.md").write_text(BRIEF)

    message = pipeline._brief_conflict(work, None)

    assert "brief.key and brief.md" in message
    for name in ("outline.json", "brief.key", "brief.md"):  # follow it: the run is no longer refused, and goes briefless
        (work / name).unlink()
    assert pipeline._brief_conflict(work, None) is None


def test_e3_following_the_no_brief_advice_goes_on_without_a_brief_and_without_a_loop(
        tmp_path, monkeypatch, calls, build):
    briefed(tmp_path, monkeypatch)
    with pytest.raises(RuntimeError, match="written with a brief; this run has none") as refused:
        pipeline.get_script("topic", 4, build, skip_critic=False)
    for name in ("outline.json", "script.json", "script.meta.json", "chapter_01.json", "chapter_02.json",
                 "brief.key", "brief.md"):  # exactly what the refusal lists
        assert name.split(".")[0].replace("_01", "").replace("_02", "") in str(refused.value)
        (build / name).unlink(missing_ok=True)
    n = len(calls)

    rerun(monkeypatch)

    assert len(calls) > n and all("Research brief" not in p for _, _, p in calls[n:])
    assert (build / "brief.key").read_text() == "none" and not (build / "brief.md").exists()


def test_row_11_a_no_brief_build_with_a_stray_brief_md_goes_on_briefless(tmp_path, monkeypatch, calls, build):
    """S = "none" is a real choice, written by a no-brief stamp: a brief.md next to it is not adopted (as before)."""
    run_cli(monkeypatch, "topic", "--script-only")
    (build / "brief.md").write_text(BRIEF)
    n = len(calls)

    rerun(monkeypatch)

    assert len(calls) == n and (build / "brief.key").read_text() == "none"
    assert kept_brief(build) is None


@pytest.mark.parametrize("brief_run", [True, False], ids=["with-a-brief", "without"])
def test_a_stamp_writer_run_twice_changes_nothing_the_second_time(tmp_path, brief_run):
    work = tmp_path / "x"
    work.mkdir()
    pipeline._stamp_brief(work, BRIEF if brief_run else None)
    before = snapshot(work)

    pipeline._stamp_brief(work, BRIEF if brief_run else None)

    assert snapshot(work) == before


def test_row_13_the_pilot_names_what_is_wrong_with_each_file(pilot, capsys):
    """R8: a link to nothing is named as one, a folder as a file that is not one, text as not UTF-8."""
    cases = {"dangling": "is a link to nothing", "folder": "is not a file", "nonutf8": "is not UTF-8 text",
             "loop": "is a link that loops", "fifo": "is not a file"}
    for which in ("S", "B"):
        for shape, phrase in cases.items():
            path = pilot.work / NAMES[which]
            if os.path.lexists(path):
                if path.is_dir() and not path.is_symlink():
                    path.rmdir()
                else:
                    path.unlink()
            make_shape(path, shape, "x")
            with deadline():
                code = make_pilot.main(["copy", "pilot demo", "the film"])
            err = capsys.readouterr().err
            assert code == 2 and f"{NAMES[which]} {phrase}" in err, (which, shape, err)
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            else:
                path.unlink()
            path.write_text(BRIEF if which == "B" else brief_key(BRIEF))


def test_a_stamped_build_whose_brief_md_is_not_that_brief_is_refused_early_before_a_script_exists(
        tmp_path, monkeypatch, calls, build, capsys):
    """Assumed (fix 1): S = K but brief.md says something else (a hand edit), no script yet: the run would otherwise stamp
    "none" and drop the brief. With a script the old refusal in `_brief_conflict` applies."""
    briefed(tmp_path, monkeypatch)
    drop_script(build)
    (build / "brief.md").write_text(OTHER_BRIEF)
    before, n = snapshot(build), len(calls)

    message = usage_error(capsys, "--script-only", monkeypatch=monkeypatch)

    assert f"stamped with a brief (key {brief_key(BRIEF)}), but its brief.md is not that brief" in message
    assert snapshot(build) == before and len(calls) == n


# --- P1-24: the P1-23 review's leftovers ----------------------------------------------------------------------------------

def test_n6_a_hand_placed_brief_md_with_a_bom_and_no_stamp_prints_the_key_the_command_writes(
        tmp_path, monkeypatch, calls, build, capsys):
    """Row 1. E1 on a started script: the key in the message is `brief_key` of the brief without its BOM, and the
    printed command (utf-8-sig) writes that same key; the rerun goes on briefed. Mutant: no BOM strip in the message."""
    briefed(tmp_path, monkeypatch)
    (build / "brief.key").unlink()
    (build / "brief.md").write_bytes(b"\xef\xbb\xbf" + BRIEF.encode())
    n = len(calls)
    message = usage_error(capsys, "--script-only", monkeypatch=monkeypatch)
    printed = re.search(r"shows key ([0-9a-f]{16}), then restore", message).group(1)

    run_the_way_out(message)

    assert (build / "brief.key").read_text() == printed == brief_key(BRIEF)
    capsys.readouterr()
    rerun(monkeypatch)
    assert "using the one this script was written with" in capsys.readouterr().out and len(calls) == n


def test_n10_an_odd_seed_brief_key_gives_exactly_one_reject_line_that_holds_the_command(
        folder, monkeypatch, calls, build, capsys):
    """Row 2 (E1). The reason ends in a command on its own line; the reject line joins it: one line, with `python -c`
    inside it, and no output line of its own that starts with the command. Mutant: no join."""
    seed_run(monkeypatch, folder)
    (folder / "brief.key").unlink()
    (folder / "brief.key").mkdir()
    for name in ("chapter_02.json", "script.json", "script.meta.json"):
        (build / name).unlink()
    capsys.readouterr()

    rerun(monkeypatch)

    lines = capsys.readouterr().out.splitlines()
    rejects = [x for x in lines if x.startswith("• script: not seeding")]
    assert len(rejects) == 1 and "python -c" in rejects[0]
    assert not [x for x in lines if x.startswith("python -c")]


def test_row_4_the_mismatch_refusal_has_three_ways_out_in_order_and_the_middle_one_works(
        tmp_path, monkeypatch, calls, build, capsys):
    """Wording 2 and E1 of the design check: `--brief <work>/brief.md` goes on with the edit that is there."""
    briefed(tmp_path, monkeypatch)
    drop_script(build)
    (build / "brief.md").write_text(OTHER_BRIEF)

    message = usage_error(capsys, "--script-only", monkeypatch=monkeypatch)

    topic, here, delete = (message.index("--brief <the topic's brief.md>"), message.index("--brief <work>/brief.md"),
                           message.index("delete brief.key and brief.md"))
    assert topic < here < delete and "to use the brief.md that is there" in message
    n = len(calls)
    run_cli(monkeypatch, "topic", "--brief", str(build / "brief.md"), "--script-only")
    assert (build / "brief.key").read_text() == brief_key(OTHER_BRIEF)
    assert calls[n][0] == "outline" and all(c[2].startswith("Research brief") and "5 sigma" in c[2] for c in calls[n:])


def test_row_3_both_way_outs_point_at_the_last_runs_brief_line(tmp_path, monkeypatch, calls, build, capsys):
    briefed(tmp_path, monkeypatch)
    (build / "brief.key").unlink()
    assert "the last run's Brief line in run_report.md" in usage_error(capsys, "--script-only", monkeypatch=monkeypatch)
    make_shape(build / "brief.key", "folder", "")  # brief.key's own way out, for an odd shape
    assert "the last run's Brief line in run_report.md" in usage_error(capsys, "--script-only", monkeypatch=monkeypatch)


@pytest.fixture
def topics_pilot(pilot):
    """The pilot with a second topic folder, `topics/x`, whose brief.md the tests damage."""
    pilot.other = pilot.src.parent / "x"
    pilot.other.mkdir()
    return pilot


def find_refusal(pilot):
    with deadline(), pytest.raises(make_pilot.Refusal) as e:
        make_pilot.find_source(None, pilot.work)
    return str(e.value)


@fifo
def test_row_5_a_pipe_at_a_topics_brief_md_is_a_refusal_not_a_hang(topics_pilot):
    os.mkfifo(topics_pilot.other / "brief.md")
    message = find_refusal(topics_pilot)
    assert f"{topics_pilot.other / 'brief.md'} can't be read (not a file (a folder or pipe))" in message
    assert "--from topics/NAME" in message and "\n" not in message


@pytest.mark.parametrize("shape,what", [("folder", "not a file (a folder or pipe)"), ("nonutf8", "not UTF-8 text"),
                                        ("dangling", "FileNotFoundError"), ("link_to_folder", "not a file (a folder or pipe)")])
def test_rows_6_7_and_e2_each_unreadable_topic_brief_says_what_is_wrong(topics_pilot, shape, what):
    make_shape(topics_pilot.other / "brief.md", shape, "x")
    assert f"{topics_pilot.other / 'brief.md'} can't be read ({what})" in find_refusal(topics_pilot)


def test_row_8_regular_briefs_match_with_and_without_a_bom_and_through_a_link(topics_pilot):
    """As before: the pilot's kept brief is found by content in the one topic that holds it."""
    src = topics_pilot.src
    assert make_pilot.find_source(None, topics_pilot.work) == src
    (src / "brief.md").write_bytes(b"\xef\xbb\xbf" + PILOT_BRIEF.encode())
    assert make_pilot.find_source(None, topics_pilot.work) == src, "one leading BOM is not part of the brief"
    (src / "brief.md").unlink()
    (topics_pilot.other / "real.md").write_text(PILOT_BRIEF)
    (src / "brief.md").symlink_to(topics_pilot.other / "real.md")
    assert make_pilot.find_source(None, topics_pilot.work) == src, "a link to a valid brief is read through"
