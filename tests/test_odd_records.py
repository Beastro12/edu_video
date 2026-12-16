"""P1-20: the build records' odd shapes. `seed` (D23), `style` (D25) and `ai_video` (D35) are hand-editable files
in build/<slug>/. Whatever sits at their path (a folder, a FIFO, a link to nothing, a loop, text that is not
UTF-8, a trailing newline) is one line, never a traceback, never a hang and never a silent "no record".

The state table is the cells below: reading (style, ai_video: exit 2; seed: a reject line and the run goes on),
writing and deleting (a folder or FIFO: RecordInTheWay, exit 1, nothing bought), the Ctrl-C step, and the
pilot tool's reader. Every test that could block on a FIFO runs under `deadline`: a hang is a failure in 4 s,
never a stalled suite."""
import contextlib
import os
import re
import shutil
import signal
import stat
from pathlib import Path

import pytest
from pilot_world import pilot_fixture, world_fixture  # noqa: F401
from test_brief import BRIEF, OUTLINE, build, calls, drop, folder, reject_lines, rerun, seed_run  # noqa: F401
from test_veo_record import film_fixture, out, stat_of  # noqa: F401  (film_fixture is the `film` fixture)

import config
import pipeline
import run_report
from scripts import make_pilot

fifo = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no os.mkfifo here")


class Hung(BaseException):
    """Not an Exception, let alone an OSError (as TimeoutError is): the code under test catches OSError, and would
    swallow the alarm and report 'no record' instead of the hang."""


@contextlib.contextmanager
def deadline(seconds=4):
    """SIGALRM raises in the main thread, which interrupts a blocking open(): a FIFO read that waits for a
    writer fails the test instead of hanging the suite."""
    def hang(signum, frame):
        raise Hung(f"blocked for {seconds} s (a FIFO opened for reading?)")

    old = signal.signal(signal.SIGALRM, hang)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


SHAPES = ["absent", "file", "folder", "dangling", "loop", "link_valid", "link_to_folder", "fifo", "nonutf8"]


def make_shape(path: Path, shape: str, valid: str) -> None:
    """The record at `path` in one of the odd shapes; `valid` is a text the record's reader accepts."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if shape == "file":
        path.write_text(valid, encoding="utf-8")
    elif shape == "folder":
        path.mkdir()
    elif shape == "dangling":
        path.symlink_to(path.parent / "nowhere")
    elif shape == "loop":
        path.symlink_to(path)
    elif shape == "link_valid":
        real = path.parent / "real-record"
        real.write_text(valid, encoding="utf-8")
        path.symlink_to(real)
    elif shape == "link_to_folder":
        (path.parent / "real-folder").mkdir()
        path.symlink_to(path.parent / "real-folder")
    elif shape == "fifo":
        if not hasattr(os, "mkfifo"):
            pytest.skip("no os.mkfifo here")
        os.mkfifo(path)
    elif shape == "nonutf8":
        path.write_bytes(b"\xff\xfe\x00bad")


def snapshot(root: Path) -> dict:
    """Everything under root, by kind and bytes, links not followed: 'nothing was written' is exact."""
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_symlink():
            out[str(p.relative_to(root))] = ("link", os.readlink(p))
        elif p.is_dir():
            out[str(p.relative_to(root))] = ("dir",)
        elif stat.S_ISREG(p.lstat().st_mode):
            out[str(p.relative_to(root))] = ("file", p.read_bytes(), p.stat().st_mtime_ns)
        else:
            out[str(p.relative_to(root))] = ("other",)
    return out


RECORDS = {  # name: (file name, a valid text, the reader, the value it returns for that text)
    "style": (config.STYLE_FILE, "calm\n", pipeline._recorded_style, "calm"),
    "ai_video": (config.VEO_FILE, "off\n", pipeline._recorded_veo, "off"),
}


# --- reading: style and ai_video (exit 2, one line) ---------------------------------------------------------------

READ_RAISES = {"folder": "is a folder", "dangling": "is a link to nothing", "loop": "is a link to nothing",
               "link_to_folder": "is a link to a folder", "fifo": "is not a file", "nonutf8": "cannot be read"}
VEO_WAY_OUT = "write `off` (or `on`) into a new file at {path}: a build with no record is on by default and may buy Veo clips"


def way_out_is_right(record, shape, message, path):
    """The way out each record names: style, as before (S2 aside); ai_video says what deleting does (A, E3)."""
    if shape == "link_to_folder":  # S2: `rm -r` on a folder's advice would empty the link's target
        assert "delete the link, not the folder" in message and f"({path.parent / 'real-folder'})" in message
    if record == "ai_video":
        assert VEO_WAY_OUT.format(path=path) in message and "fix or delete the file" not in message
    elif shape != "link_to_folder":
        assert "fix or delete the file" in message


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("record", RECORDS)
def test_the_reader_says_none_only_when_nothing_is_there_and_names_the_file_otherwise(tmp_path, record, shape):
    name, valid, reader, value = RECORDS[record]
    work = tmp_path / "build" / "x"
    make_shape(work / name, shape, valid)

    with deadline():
        if shape in READ_RAISES:
            with pytest.raises(ValueError) as e:
                reader(work)
            message = str(e.value)
            assert str(work / name) in message and READ_RAISES[shape] in message
            way_out_is_right(record, shape, message, work / name)
            assert "\n" not in message
        else:
            assert reader(work) == (None if shape == "absent" else value), "a link to a valid file is read through"


@pytest.mark.parametrize("estimate", [False, True], ids=["run", "estimate"])
@pytest.mark.parametrize("shape", sorted(READ_RAISES))
@pytest.mark.parametrize("record", RECORDS)
def test_an_odd_style_or_ai_video_record_is_a_usage_error_before_anything_is_made(film, capsys, record, shape, estimate):
    """Style: new for a folder, a link to nothing and a FIFO (a traceback, silence, a hang). ai_video: new for a link
    to nothing and a FIFO. A non-UTF-8 style record was exit 2 already, now naming the file (E1)."""
    name, valid, _, _ = RECORDS[record]
    make_shape(film.work / name, shape, valid)
    before = snapshot(film.work)

    with deadline(), pytest.raises(SystemExit) as stop:
        film.run(*(["--estimate"] if estimate else []))

    assert stop.value.code == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert "Traceback" not in "\n".join(err)
    last = err[-1]
    assert str(film.work / name) in last and READ_RAISES[shape] in last
    way_out_is_right(record, shape, last, film.work / name)
    assert snapshot(film.work) == before and film.veos == [] and film.images == []
    assert not (film.work / "run_report.md").exists()


def test_a_bad_style_record_is_reported_before_a_bad_ai_video_record(film, capsys):
    (film.work).mkdir(parents=True)
    (film.work / config.STYLE_FILE).mkdir()
    (film.work / config.VEO_FILE).write_bytes(b"\xff\xfe")

    with pytest.raises(SystemExit):
        film.run()

    err = capsys.readouterr().err
    assert config.STYLE_FILE in err and config.VEO_FILE not in err.replace(str(film.work / config.STYLE_FILE), "")


@pytest.mark.parametrize("record", RECORDS)
def test_a_link_to_a_valid_record_is_read_through_and_a_run_goes_on(film, record):
    name, valid, _, _ = RECORDS[record]
    make_shape(film.work / name, "link_valid", valid)

    with deadline():
        film.run("--estimate")

    assert (film.work / name).is_symlink(), "an estimate writes nothing"


# --- writing: a folder or FIFO in the way (E2: the writers are called directly; main exits 2 first) --------------

def write_style(work):
    pipeline._record_style(work)


def write_veo(work):
    pipeline._record_veo(work, "off", "--no-ai-video")


WRITERS = {"style": (config.STYLE_FILE, write_style, "calm\n"), "ai_video": (config.VEO_FILE, write_veo, "off\n")}


@pytest.mark.parametrize("shape", ["folder", "fifo"])
@pytest.mark.parametrize("record", WRITERS)
def test_a_writer_refuses_a_folder_or_a_fifo_in_one_line_and_writes_nothing(tmp_path, record, shape):
    name, writer, valid = WRITERS[record]
    work = tmp_path / "x"
    make_shape(work / name, shape, valid)
    before = snapshot(work)

    with deadline(), pytest.raises(pipeline.RecordInTheWay) as e:
        writer(work)

    assert type(e.value) is pipeline.RecordInTheWay, "not RecordNotSaved: the choice was not lost, the name is taken"
    assert str(work / name) in str(e.value) and "delete it, then rerun" in str(e.value) and "\n" not in str(e.value)
    assert snapshot(work) == before, "no partial file either"


def test_record_in_the_way_is_a_value_error_and_never_an_os_error():
    """E9: `_record_veo` turns an OSError into RecordNotSaved ('your choice was NOT saved'), which would be false."""
    assert issubclass(pipeline.RecordInTheWay, ValueError) and not issubclass(pipeline.RecordInTheWay, OSError)
    assert not issubclass(pipeline.RecordInTheWay, pipeline.RecordNotSaved)


@pytest.mark.parametrize("shape", ["dangling", "loop", "link_valid", "link_to_folder"])
@pytest.mark.parametrize("record", WRITERS)
def test_a_writer_replaces_a_link_with_a_regular_file_and_never_touches_what_it_pointed_at(tmp_path, record, shape):
    """P3-9 adv_3, for every link: os.replace replaces the link itself. A dangling or looping link counts as
    different (E2): the writer does not read it raw."""
    name, writer, valid = WRITERS[record]
    work = tmp_path / "x"
    other = "flat\n" if record == "style" else "on\n"  # what a valid link's target says: different from what is written
    make_shape(work / name, shape, other)
    target = work / "real-record"
    target_before = target.read_bytes() if target.is_file() else None

    with deadline():
        writer(work)

    path = work / name
    assert not path.is_symlink() and path.read_text() == (valid if record == "ai_video" else "calm")
    assert (target.read_bytes() if target.is_file() else None) == target_before
    assert not list(work.glob("*.partial-*"))


# --- seed: the reader (a reject line, the run goes on) -------------------------------------------------------------

def seed_rerun(monkeypatch, folder, build, capsys, damage):
    """A seeded build with chapter 2 and the script deleted, and its `seed` record in the shape `damage` makes."""
    seed_run(monkeypatch, folder)
    (build / "seed").unlink()
    damage(build / "seed")
    drop(build, "chapter_02.json", "script.json", "script.meta.json")
    capsys.readouterr()
    with deadline():
        rerun(monkeypatch)
    return capsys.readouterr().out


SEED_REJECTS = {"folder": "is a folder", "dangling": "is a link to nothing", "loop": "is a link to nothing",
                "link_to_folder": "is a link to a folder", "fifo": "is not a file", "nonutf8": "cannot be read"}


@pytest.mark.parametrize("shape", sorted(SEED_REJECTS))
def test_an_odd_seed_record_is_one_reject_line_and_the_writer_fills_the_gap(
        folder, monkeypatch, calls, build, capsys, shape):
    """S2: a link to nothing was silently 'no record'. Folder and non-UTF-8 were one line already (as 'cannot read
    it'); a FIFO would have blocked the run."""
    out = seed_rerun(monkeypatch, folder, build, capsys, lambda p: make_shape(p, shape, str(folder)))

    lines = reject_lines(out)
    assert len(lines) == 1 and SEED_REJECTS[shape] in lines[0] and str(build / "seed") in lines[0], lines
    assert [c[0] for c in calls] == ["chapter", "review"], "the run went on, unseeded: the writer filled the gap"
    assert "Traceback" not in out


@pytest.mark.parametrize("ending", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_a_hand_edited_seed_record_with_a_trailing_newline_still_seeds(folder, monkeypatch, calls, build, capsys, ending):
    """S1 and E6: `_read_record` reads with universal newlines, so a CRLF arrives as LF and one strip covers both."""
    out = seed_rerun(monkeypatch, folder, build, capsys, lambda p: p.write_bytes(str(folder.resolve()).encode() + ending.encode()))

    assert reject_lines(out) == [] and calls == [], "seeded from the recorded folder, nothing called"
    assert (build / "chapter_02.json").exists()


def test_the_seed_strip_takes_one_newline_and_nothing_else(folder, tmp_path, monkeypatch, calls, build, capsys):
    """A path may legally end in spaces: only the trailing newline goes. The folder is renamed so that stripping
    the space too would name a folder that does not exist."""
    spaced = tmp_path / "topics" / "demo "
    seed_run(monkeypatch, folder)
    shutil.move(folder, spaced)
    seed_run(monkeypatch, spaced)  # records the spaced path
    assert (build / "seed").read_text() == str(spaced.resolve())
    (build / "seed").write_text(str(spaced.resolve()) + "\n")
    drop(build, "chapter_02.json", "script.json", "script.meta.json")
    capsys.readouterr()

    rerun(monkeypatch)

    assert reject_lines(capsys.readouterr().out) == [] and calls == []
    (build / "seed").write_text(str(spaced.resolve()).rstrip() + "\n")  # the space lost: a folder that is not there
    drop(build, "chapter_02.json", "script.json", "script.meta.json")
    rerun(monkeypatch)
    assert len(reject_lines(capsys.readouterr().out)) == 1


# --- seed: the writer and the deleter (RecordInTheWay: exit 1, nothing bought) -------------------------------------

def outcome(build) -> str:
    return re.search(r"^- \*\*Outcome:\*\* (.*)$", (build / "run_report.md").read_text(), flags=re.M).group(1)


def test_a_folder_at_seed_stops_the_first_stamp_in_one_line_and_a_rerun_goes_on_once_it_is_gone(
        folder, monkeypatch, calls, build, capsys):
    """W1, the deleter: `_stamp_brief` unlinks the old record first, and the build has no stamp yet."""
    build.mkdir(parents=True)
    (build / "seed").mkdir()

    for _ in range(2):  # E5: a rerun with the folder still there refuses again
        with deadline(), pytest.raises(SystemExit) as stop:
            seed_run(monkeypatch, folder)
        assert stop.value.code == 1
        err = capsys.readouterr().err.strip()
        assert "Traceback" not in err and err.splitlines() == [
            f"{build / 'seed'} is a folder, not a file; delete it, then rerun"]
        assert calls == [] and not (build / "brief.key").exists() and not (build / "script.json").exists()
        assert outcome(build).startswith("stopped at script: RecordInTheWay") and (build / "seed").is_dir()

    (build / "seed").rmdir()
    seed_run(monkeypatch, folder)
    assert (build / "seed").read_text() == str(folder.resolve()) and (build / "script.json").exists()


def test_a_folder_at_seed_stops_the_record_write_when_the_stamp_is_unchanged(folder, tmp_path, monkeypatch, calls, build, capsys):
    """`_record_seed`: the stamp matches, so the deleter doesn't run, and the writer meets the folder."""
    seed_run(monkeypatch, folder)
    other = tmp_path / "topics" / "demo2"
    shutil.copytree(folder, other)
    (build / "seed").unlink()
    (build / "seed").mkdir()
    drop(build, "chapter_02.json", "script.json", "script.meta.json")
    capsys.readouterr()

    with deadline(), pytest.raises(SystemExit) as stop:
        seed_run(monkeypatch, other)

    assert stop.value.code == 1 and calls == []
    assert capsys.readouterr().err.strip() == f"{build / 'seed'} is a folder, not a file; delete it, then rerun"
    assert (build / "seed").is_dir() and not (build / "chapter_02.json").exists(), "nothing copied in"


@pytest.mark.parametrize("shape", ["fifo", "dangling", "loop", "link_to_folder"])
def test_the_deleter_still_unlinks_a_pipe_or_a_link_quietly(tmp_path, shape):
    """E4: only a folder is refused. The stamp changed, so the old record ends, whatever it was."""
    work = tmp_path / "x"
    make_shape(work / config.SEED_FILE, shape, "")

    with deadline():
        pipeline._stamp_brief(work, None)

    assert not os.path.lexists(work / config.SEED_FILE) and (work / config.BRIEF_KEY_FILE).read_text() == "none"


def test_the_seed_writer_refuses_a_fifo_and_replaces_a_link(tmp_path):
    work = tmp_path / "x"
    seed = tmp_path / "topic"
    seed.mkdir()
    make_shape(work / config.SEED_FILE, "fifo", "")
    with deadline(), pytest.raises(pipeline.RecordInTheWay):
        pipeline._record_seed(work, seed)
    (work / config.SEED_FILE).unlink()
    for shape in ("dangling", "loop"):
        make_shape(work / config.SEED_FILE, shape, "")
        with deadline():
            pipeline._record_seed(work, seed)
        assert not (work / config.SEED_FILE).is_symlink() and (work / config.SEED_FILE).read_text() == str(seed.resolve())
        (work / config.SEED_FILE).unlink()


def test_the_main_handler_catches_only_the_one_error_type(film, monkeypatch):
    """Not ValueError in general: any other ValueError in the run is still a traceback (it would be a bug)."""
    def boom(work):
        raise ValueError("a different problem")

    monkeypatch.setattr(pipeline, "_record_style", boom)
    with pytest.raises(ValueError, match="a different problem"):
        film.run()


def test_a_record_in_the_way_inside_a_run_ends_it_in_exit_1_and_the_report_names_it(film, monkeypatch, capsys):
    def blocked(work):
        raise pipeline.RecordInTheWay(f"{work / config.STYLE_FILE} is a folder, not a file; delete it, then rerun")

    monkeypatch.setattr(pipeline, "_record_style", blocked)
    with pytest.raises(SystemExit) as stop:
        film.run("--no-ai-video")

    assert stop.value.code == 1 and capsys.readouterr().err.count("delete it, then rerun") == 1
    assert film.veos == [] and film.images == []
    assert outcome(film.work).startswith("stopped at script: RecordInTheWay")


# --- the Ctrl-C step (S3) -----------------------------------------------------------------------------------------

def ctrl_c_step(tmp_path, allow_veo):
    work = tmp_path / "build" / "a-film"
    with pytest.raises(KeyboardInterrupt), run_report.recording(work, "A film", None, None, allow_veo=allow_veo):
        raise KeyboardInterrupt
    text = (work / "run_report.md").read_text(encoding="utf-8")
    return next(line for line in text.splitlines() if "Stopped by Ctrl-C" in line)


def test_the_ctrl_c_step_names_the_veo_job_only_for_a_run_that_could_buy_one(tmp_path):
    allowed = ctrl_c_step(tmp_path / "a", allow_veo=True)
    not_allowed = ctrl_c_step(tmp_path / "b", allow_veo=False)

    assert allowed == ("- Stopped by Ctrl-C at setup; rerun the same command to resume (nothing finished is bought "
                       "again; a Veo job abandoned on Ctrl-C is counted as paid, and a rerun asks Veo again).")
    assert not_allowed == ("- Stopped by Ctrl-C at setup; rerun the same command to resume "
                           "(nothing finished is bought again).")


def test_a_ctrl_c_in_a_no_ai_video_run_says_nothing_of_veo(film, monkeypatch):
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(pipeline, "make_visual", interrupt)
    with pytest.raises(KeyboardInterrupt):
        film.run("--no-ai-video")
    assert "Veo job" not in film.report().split("Next steps", 1)[1]


# --- the pilot tool's reader (E8) ----------------------------------------------------------------------------------

@fifo
def test_the_pilot_readers_return_none_for_a_pipe_without_opening_it(tmp_path):
    path = tmp_path / "record"
    os.mkfifo(path)
    with deadline():
        assert make_pilot.read_text_file(path) is None


def test_the_pilot_reader_still_reads_a_file_and_a_link_to_one_and_says_none_for_the_rest(tmp_path):
    (tmp_path / "f").write_text("flat\n")
    (tmp_path / "l").symlink_to(tmp_path / "f")
    (tmp_path / "d").mkdir()
    (tmp_path / "b").symlink_to(tmp_path / "nowhere")
    (tmp_path / "u").write_bytes(b"\xff")
    got = [make_pilot.read_text_file(tmp_path / n) for n in ("f", "l", "d", "b", "u", "absent")]
    assert got == ["flat\n", "flat\n", None, None, None, None]


@fifo
@pytest.mark.parametrize("where", ["pilot", "film"])
def test_copy_refuses_a_pilot_or_film_style_record_that_is_a_pipe_in_under_five_seconds(pilot, capsys, where):
    if where == "pilot":
        record = pilot.work / "style"
        record.unlink()
    else:
        pilot.film.mkdir()
        record = pilot.film / "style"
    os.mkfifo(record)

    with deadline():
        code = make_pilot.main(["copy", "pilot demo", "the film"])

    assert code == 2 and str(record) in capsys.readouterr().err
    assert not (pilot.film / "audio").exists()


# --- a sequence of real runs: the refusal, the fix, the rerun --------------------------------------------------------

@pytest.mark.parametrize("record", RECORDS)
def test_a_record_that_is_a_link_to_nothing_refuses_the_run_and_deleting_it_lets_the_next_one_go_on(film, capsys, record):
    name, valid, _, _ = RECORDS[record]
    make_shape(film.work / name, "dangling", valid)
    with pytest.raises(SystemExit) as stop:
        film.run("--no-ai-video")
    assert stop.value.code == 2 and film.veos == [] and film.images == []
    capsys.readouterr()

    (film.work / name).unlink()
    film.run("--no-ai-video")

    assert (film.work / "run_report.md").exists() and film.images, "the rerun made its pictures"
    assert (film.work / config.VEO_FILE).read_text() == "off\n"
    assert (film.work / config.STYLE_FILE).read_text().strip() == config.STYLE


# --- fix round 1 ---------------------------------------------------------------------------------------------------

# C1: a link is never "unchanged". Its target can change later, and this build's choice with it.

def test_c1_a_link_to_another_builds_off_is_replaced_so_that_the_other_turning_on_cannot_buy_veo(film, tmp_path):
    """The reviewer's sequence: A's ai_video is a link to B's `off`; A runs --no-ai-video; B turns on; A reruns with
    no flag: 2 Veo clips on 23690f9."""
    other = tmp_path / "other-build" / "ai_video"
    other.parent.mkdir(parents=True)
    other.write_text("off\n")
    film.work.mkdir(parents=True)
    (film.work / config.VEO_FILE).symlink_to(other)

    film.run("--no-ai-video")
    assert not (film.work / config.VEO_FILE).is_symlink() and film.record() == "off\n"
    assert other.read_text() == "off\n", "the target is untouched"

    other.write_text("on\n")  # the other build turns Veo on
    film.run()

    assert film.veos == [], "this build said off itself; nothing the other build does reaches it"
    assert film.record() == "off\n"


@pytest.mark.parametrize("target, flag, written", [("off\n", "--no-ai-video", "off\n"), ("on\n", "--no-ai-video", "off\n"),
                                                   ("on\n", "--ai-video", "on\n"), ("off\n", "--ai-video", "on\n")])
def test_c1_a_link_to_a_file_is_replaced_by_the_choice_the_run_writes(film, tmp_path, target, flag, written):
    """E6: a link to a file that says `on`, with --no-ai-video, is replaced by `off` (true before; pinned)."""
    real = tmp_path / "real"
    real.write_text(target)
    film.work.mkdir(parents=True)
    (film.work / config.VEO_FILE).symlink_to(real)

    film.run(flag)

    assert not (film.work / config.VEO_FILE).is_symlink() and film.record() == written
    assert real.read_text() == target


def test_c1_v2_a_default_on_run_writes_nothing_and_leaves_a_link_that_reads_on(film, tmp_path):
    real = tmp_path / "real"
    real.write_text("on\n")
    film.work.mkdir(parents=True)
    (film.work / config.VEO_FILE).symlink_to(real)

    film.run()

    assert (film.work / config.VEO_FILE).is_symlink() and real.read_text() == "on\n", "D35: default-on writes nothing"
    assert len(film.veos) == 2


def test_an_estimate_with_a_link_at_ai_video_writes_nothing_and_reads_through_it(film, tmp_path, out):
    real = tmp_path / "real"
    real.write_text("off\n")
    film.work.mkdir(parents=True)
    (film.work / config.VEO_FILE).symlink_to(real)
    before = snapshot(film.work)

    film.run("--estimate")

    assert snapshot(film.work) == before and (film.work / config.VEO_FILE).is_symlink()
    assert "• ai video: off (recorded in the build)" in out()


def test_c1_a_link_that_cannot_be_replaced_still_says_what_it_read(film, tmp_path, monkeypatch, capsys):
    """E2: the RecordNotSaved message names what a readable link says ('the build still says on')."""
    real = tmp_path / "real"
    real.write_text("on\n")
    film.work.mkdir(parents=True)
    (film.work / config.VEO_FILE).symlink_to(real)
    real_write = pipeline._write_text

    def write(path, text):
        if Path(path).name == config.VEO_FILE:
            raise OSError("disk full")
        return real_write(path, text)

    monkeypatch.setattr(pipeline, "_write_text", write)
    with pytest.raises(SystemExit) as stop:
        film.run("--no-ai-video")

    assert stop.value.code == 1
    assert "the build still says on" in capsys.readouterr().err and (film.work / config.VEO_FILE).is_symlink()


def test_c1_s_a_link_at_style_is_replaced_even_when_its_target_says_the_runs_style(tmp_path):
    work = tmp_path / "x"
    work.mkdir()
    real = tmp_path / "real-style"
    real.write_text(config.STYLE + "\n")
    (work / config.STYLE_FILE).symlink_to(real)

    pipeline._record_style(work)

    assert not (work / config.STYLE_FILE).is_symlink() and (work / config.STYLE_FILE).read_text() == config.STYLE
    assert real.read_text() == config.STYLE + "\n"


def test_c1_d_a_link_at_seed_is_replaced_even_when_its_target_says_the_seed(tmp_path):
    work, seed = tmp_path / "x", tmp_path / "topic"
    work.mkdir()
    seed.mkdir()
    real = tmp_path / "real-seed"
    real.write_text(str(seed.resolve()))
    (work / config.SEED_FILE).symlink_to(real)

    pipeline._record_seed(work, seed)

    assert not (work / config.SEED_FILE).is_symlink() and (work / config.SEED_FILE).read_text() == str(seed.resolve())
    assert real.read_text() == str(seed.resolve())


def test_d_a_seed_record_with_a_trailing_newline_is_not_rewritten_for_the_same_folder(tmp_path):
    work, seed = tmp_path / "x", tmp_path / "topic"
    work.mkdir()
    seed.mkdir()
    path = work / config.SEED_FILE
    for ending in (b"\n", b"\r\n"):
        path.write_bytes(str(seed.resolve()).encode() + ending)
        os.utime(path, ns=(10**18, 10**18))
        before = stat_of(path)

        pipeline._record_seed(work, seed)

        assert stat_of(path) == before, f"{ending!r}: the same record as the reader sees it"
    path.write_text(str(seed.resolve()) + "\n\n")  # two newlines: not the same record
    pipeline._record_seed(work, seed)
    assert path.read_text() == str(seed.resolve())


# A (E3, E6): the refusal says what deleting does, for an invalid value too, and never says to write into the odd file.

@pytest.mark.parametrize("bad", [b"maybe\n", b"", b"ON\n"], ids=repr)
@pytest.mark.parametrize("via_link", [False, True], ids=["file", "link"])
def test_an_invalid_ai_video_value_says_what_deleting_it_does(film, capsys, bad, via_link):
    path = film.work / config.VEO_FILE
    film.work.mkdir(parents=True)
    if via_link:
        (film.work / "real").write_bytes(bad)
        path.symlink_to(film.work / "real")
    else:
        path.write_bytes(bad)

    with pytest.raises(SystemExit) as stop:
        film.run("--estimate")

    err = capsys.readouterr().err
    assert stop.value.code == 2 and "which is not on or off; delete it, then write `off` (or `on`) into a new file at " in err
    assert f"{path}: a build with no record is on by default and may buy Veo clips" in err
    assert "fix or delete" not in err


def test_the_refusal_never_tells_anyone_to_write_into_the_odd_file(film, capsys):
    """On a FIFO that blocks; on a link to nothing or to a folder it writes outside the build."""
    (film.work / config.VEO_FILE).parent.mkdir(parents=True)
    (film.work / config.VEO_FILE).symlink_to(film.work / "elsewhere")
    with pytest.raises(SystemExit):
        film.run()
    err = capsys.readouterr().err
    assert "delete it, then write" in err and "write `off` (or `on`) into the file" not in err


# S2: a link to a folder says so: `rm -r` on "is a folder" would empty the link's target.

@pytest.mark.parametrize("record", RECORDS)
def test_s2_a_link_to_a_folder_is_called_a_link_and_the_advice_spares_the_folder(film, capsys, record):
    name, valid, _, _ = RECORDS[record]
    make_shape(film.work / name, "link_to_folder", valid)
    with pytest.raises(SystemExit):
        film.run("--estimate")
    err = capsys.readouterr().err
    assert f"is a link to a folder ({film.work / 'real-folder'})" in err and "delete the link, not the folder" in err
    assert "is a folder, not a file" not in err


# S1: a regular file swapped for a FIFO between the type check and the open must not hang the run. The hook swaps
# once, at the first of: `os.stat` of the path (after the real call: the check passed) or `os.open` of it (before the
# real call). On 23690f9 the stat comes first and the blocking open follows.

@pytest.fixture
def swap_for_fifo(monkeypatch):
    if not hasattr(os, "mkfifo"):
        pytest.skip("no os.mkfifo here")

    def arm(path: Path):
        done = []
        real_stat, real_open = os.stat, os.open

        def swap():
            os.unlink(path)
            os.mkfifo(path)
            done.append(1)

        def stat_(p, *args, **kwargs):
            result = real_stat(p, *args, **kwargs)
            if not done and str(p) == str(path):  # compared as strings: pathlib's own stat would recurse
                swap()
            return result

        def open_(p, *args, **kwargs):
            if not done and str(p) == str(path):
                swap()
            return real_open(p, *args, **kwargs)

        monkeypatch.setattr(os, "stat", stat_)
        monkeypatch.setattr(os, "open", open_)
        return done

    return arm


@pytest.mark.parametrize("record", RECORDS)
def test_s1_a_record_swapped_for_a_fifo_after_the_check_is_the_non_file_outcome_not_a_hang(tmp_path, swap_for_fifo, record):
    name, valid, reader, _ = RECORDS[record]
    work = tmp_path / "x"
    make_shape(work / name, "file", valid)
    done = swap_for_fifo(work / name)

    with deadline(), pytest.raises(ValueError) as e:
        reader(work)

    assert done == [1] and stat.S_ISFIFO(os.lstat(work / name).st_mode), "the swap happened, once"
    assert "is not a file" in str(e.value) and str(work / name) in str(e.value)


def test_s1_the_seed_writer_and_reader_survive_the_same_swap(tmp_path, swap_for_fifo):
    work, seed = tmp_path / "x", tmp_path / "topic"
    seed.mkdir()
    make_shape(work / config.SEED_FILE, "file", "/some/other/folder")
    done = swap_for_fifo(work / config.SEED_FILE)

    with deadline():
        pipeline._record_seed(work, seed)  # reads the record: the swap makes it unreadable, so it is replaced

    assert done == [1] and (work / config.SEED_FILE).read_text() == str(seed.resolve())


def test_s1_the_seed_reader_says_it_is_not_a_file_after_the_swap(folder, monkeypatch, calls, build, capsys, swap_for_fifo):
    seed_run(monkeypatch, folder)
    drop(build, "chapter_02.json", "script.json", "script.meta.json")
    done = swap_for_fifo(build / "seed")
    capsys.readouterr()

    with deadline():
        rerun(monkeypatch)

    lines = reject_lines(capsys.readouterr().out)
    assert done == [1] and len(lines) == 1 and "is not a file" in lines[0], lines


def test_s1_the_pilot_reader_survives_the_same_swap(tmp_path, swap_for_fifo):
    path = tmp_path / "record"
    path.write_text("flat\n")
    done = swap_for_fifo(path)

    with deadline():
        assert make_pilot.read_text_file(path) is None

    assert done == [1] and stat.S_ISFIFO(os.lstat(path).st_mode)


# S3: the three gaps the reviewer's mutants found.

def test_s3_r4_a_seed_record_ending_in_two_newlines_loses_one_and_is_rejected(folder, monkeypatch, calls, build, capsys):
    out = seed_rerun(monkeypatch, folder, build, capsys,
                     lambda p: p.write_bytes(str(folder.resolve()).encode() + b"\n\n"))

    lines = reject_lines(out)
    assert len(lines) == 1 and "does not exist" in lines[0], "one newline is stripped, so `path\\n` remains"
    assert [c[0] for c in calls] == ["chapter", "review"]


@fifo
def test_s3_r6_the_seed_writer_replaces_a_link_to_a_fifo_without_opening_it(tmp_path):
    work, seed = tmp_path / "x", tmp_path / "topic"
    work.mkdir()
    seed.mkdir()
    os.mkfifo(tmp_path / "pipe")
    (work / config.SEED_FILE).symlink_to(tmp_path / "pipe")

    with deadline():
        pipeline._record_seed(work, seed)

    assert not (work / config.SEED_FILE).is_symlink() and (work / config.SEED_FILE).read_text() == str(seed.resolve())
    assert stat.S_ISFIFO(os.lstat(tmp_path / "pipe").st_mode), "the pipe itself is untouched"


@pytest.mark.parametrize("device", ["/dev/zero", "/dev/null"])
def test_s3_r15_the_pilot_reader_says_none_for_a_link_to_a_device(tmp_path, device):
    """/dev/zero would read for ever (a memory error, not a hang); /dev/null reads as "" and would return text."""
    if not os.path.exists(device):
        pytest.skip(f"no {device} here")
    (tmp_path / "record").symlink_to(device)

    with deadline():
        assert make_pilot.read_text_file(tmp_path / "record") is None
