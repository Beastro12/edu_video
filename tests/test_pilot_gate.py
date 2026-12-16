"""P3-7 round 3: how `copy` knows whether the pilot has finished, and what the pipeline says about itself.

The pipeline says it (run_report.mark_running): while a run is going, build/<pilot>/running/<run id>.json
exists and some process holds its flock; a run that ends removes its own marker after writing its report.
`copy` asks the kernel, not the file's content: a marker whose lock is held is a run going; one nobody holds
is a run that was stopped before it could say so (kill -9, power loss, a report that could not be written).
Every row of the spec's state table is a test here (the recording side is in test_run_report.py), the
processes are real where a lock is the point (a holder killed with SIGKILL, a child outliving it), and every
wait has a timeout so nothing can hang the suite."""
import errno
import fcntl
import os
import signal
import socket
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest
from pilot_world import CHAPTERS, holders_fixture, pilot_fixture, tree, world_fixture  # noqa: F401

import config
import run_report
from scripts import make_pilot
from utils import load_json


class Hang(BaseException):
    """What a deadline raises: not an Exception, so nothing in the code under test can swallow it."""


@contextmanager
def deadline(seconds=15):
    def alarm(signum, frame):
        raise Hang(f"still running after {seconds} s")

    old = signal.signal(signal.SIGALRM, alarm)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def copy(*argv):
    with deadline():
        return make_pilot.main(["copy", "pilot demo", "the film", *argv])


def refused(pilot, capsys, *words, unchanged=True):
    """copy refuses (exit 2) with every word in what it says, and writes nothing: no film, no marker changed."""
    before = tree(pilot.work / config.RUNNING_DIR)
    assert copy() == 2
    err = capsys.readouterr().err
    for word in words:
        assert word in err, f"{word!r} is not in: {err}"
    assert not pilot.film.exists(), "nothing written on a refusal: not even the style record"
    if unchanged:
        assert tree(pilot.work / config.RUNNING_DIR) == before, "copy never writes or deletes a marker"
    return err


RERUN = 'python pipeline.py "pilot demo" --style flat --no-ai-video'


# --- running/ : the rows of the state table ---------------------------------------------------------------

@pytest.mark.parametrize("folder", ["none", "empty"])
def test_no_marker_and_an_empty_running_folder_pass_the_gate(pilot, folder):
    if folder == "empty":
        (pilot.work / config.RUNNING_DIR).mkdir()
    assert copy() == 0


def test_a_marker_whose_lock_is_held_is_a_run_going_and_copy_neither_waits_nor_writes(pilot, capsys):
    path = pilot.marker("run-a")
    err = refused(pilot, capsys, "the pilot is running", "let it finish, then copy", path.name)
    assert "did not finish" not in err and path.exists()


def test_a_marker_nobody_holds_is_a_run_that_was_stopped_and_copy_names_it_and_the_rerun(pilot, capsys):
    path = pilot.marker("run-a", locked=False)
    err = refused(pilot, capsys, "the pilot's last run did not finish", "was left by a run that was stopped",
                  f"rerun it: {RERUN}", str(path))
    assert "is running" not in err
    assert path.exists(), "a stale marker is removed by nobody: the pilot tool does not tidy the build"


def test_two_runs_going_are_refused_as_running(pilot, capsys):
    pilot.marker("run-a")
    pilot.marker("run-b")
    refused(pilot, capsys, "the pilot is running", "run-a.json", "run-b.json")


def test_any_run_going_wins_over_a_stopped_one_in_the_message(pilot, capsys):
    pilot.marker("run-a", locked=False)
    pilot.marker("run-b")
    err = refused(pilot, capsys, "the pilot is running", "run-b.json")
    assert "did not finish" not in err


def test_W1_a_run_that_ends_first_does_not_take_the_other_runs_marker_away(pilot, capsys):
    """Two runs of one build; the later one ends first. The earlier is still going, so copy must refuse."""
    a, b = run_report.recording(pilot.work, "pilot demo", None, None, True), \
        run_report.recording(pilot.work, "pilot demo", None, None, True)
    run_a = a.__enter__()
    b.__enter__()
    b.__exit__(None, None, None)
    err = refused(pilot, capsys, "the pilot is running", f"{run_a.run_id}.json")
    assert "did not finish" not in err
    a.__exit__(None, None, None)
    assert copy() == 0, "both ended: the pilot is finished"


# --- running/ : what can be in the way ----------------------------------------------------------------------

def make_socket(path):
    sock = socket.socket(socket.AF_UNIX)
    sock.bind(str(path))
    return sock


KINDS = ["a folder", "a link to a file", "a dangling link", "a pipe", "a socket"]


def put_in_the_way(pilot, kind, tmp_path):
    folder = pilot.work / config.RUNNING_DIR
    folder.mkdir(exist_ok=True)
    path = folder / "odd.json"
    if kind == "a folder":
        path.mkdir()
    elif kind == "a link to a file":
        path.symlink_to(pilot.work / "script.json")
    elif kind == "a dangling link":
        path.symlink_to(tmp_path / "missing")
    elif kind == "a pipe":
        os.mkfifo(path)
    else:
        return path, make_socket(path)
    return path, None


@pytest.mark.parametrize("kind", KINDS)
def test_a_folder_link_pipe_or_socket_in_a_markers_place_is_refused_by_name(pilot, capsys, tmp_path, kind):
    path, sock = put_in_the_way(pilot, kind, tmp_path)
    try:
        refused(pilot, capsys, str(path), "not a plain file", "remove it")
    finally:
        if sock:
            sock.close()


@pytest.mark.parametrize("kind", ["a file", "a link to a folder", "a dangling link"])
def test_a_running_that_is_not_a_folder_is_refused_with_the_way_out(pilot, capsys, tmp_path, kind):
    running = pilot.work / config.RUNNING_DIR
    if kind == "a file":
        running.write_text("in the way")
    else:
        (tmp_path / "elsewhere").mkdir()
        running.symlink_to(tmp_path / "elsewhere" if kind == "a link to a folder" else tmp_path / "missing")
    refused(pilot, capsys, f"{running} is not a folder; remove it")


def test_a_running_folder_that_cannot_be_listed_is_refused_naming_the_path(pilot, capsys, monkeypatch):
    pilot.marker("run-a", locked=False)
    running = pilot.work / config.RUNNING_DIR
    real = os.listdir

    def listdir(path="."):
        if Path(path) == running:
            raise PermissionError(errno.EACCES, "Permission denied")
        return real(path)

    monkeypatch.setattr(os, "listdir", listdir)
    refused(pilot, capsys, str(running), "cannot be read", "PermissionError")


def test_a_marker_that_cannot_be_examined_is_refused_naming_the_path(pilot, capsys, monkeypatch):
    path = pilot.marker("run-a", locked=False)
    real = os.lstat

    def lstat(p, *a, **k):
        if Path(p) == path:
            raise PermissionError(errno.EACCES, "Permission denied")
        return real(p, *a, **k)

    monkeypatch.setattr(os, "lstat", lstat)
    refused(pilot, capsys, str(path), "cannot be read", "PermissionError")


def swap_after_lstat(monkeypatch, path, make_real_thing):
    """E3's race: lstat says a plain file, then the name becomes something else before it is opened."""
    real = os.lstat
    plain = real(path)

    def lstat(p, *a, **k):
        if Path(p) == path:
            path.unlink()
            make_real_thing()
            return plain
        return real(p, *a, **k)

    monkeypatch.setattr(os, "lstat", lstat)


def test_a_marker_that_becomes_a_pipe_after_it_was_examined_is_not_opened_blocking(pilot, capsys, monkeypatch):
    """Opening a pipe with no writer blocks forever, unless it is opened O_NONBLOCK; and what was opened must
    be checked with fstat, since the examination before was of another file."""
    path = pilot.marker("run-a", locked=False)
    swap_after_lstat(monkeypatch, path, lambda: os.mkfifo(path))
    err = refused(pilot, capsys, "not a plain file", str(path), unchanged=False)
    assert "did not finish" not in err


def test_a_marker_that_becomes_a_link_after_it_was_examined_is_not_followed(pilot, capsys, monkeypatch):
    path = pilot.marker("run-a", locked=False)
    swap_after_lstat(monkeypatch, path, lambda: path.symlink_to(pilot.work / "script.json"))
    err = refused(pilot, capsys, "cannot be opened", str(path), unchanged=False)
    assert "did not finish" not in err


@pytest.mark.parametrize("when", ["after the folder was listed", "after the marker was examined"])
def test_a_marker_that_vanishes_meanwhile_was_a_run_that_ended(pilot, capsys, monkeypatch, when):
    path = pilot.marker("run-a", locked=False)
    if when == "after the marker was examined":
        real = os.lstat

        def lstat(p, *a, **k):
            found = real(p, *a, **k)
            if Path(p) == path:
                path.unlink()
            return found

        monkeypatch.setattr(os, "lstat", lstat)
    else:
        real, calls = os.listdir, []

        def listdir(p="."):
            names = real(p)
            if Path(p) == path.parent:
                calls.append(p)
                if len(calls) == 2:  # the first listing is the snapshot's; the second is the gate's
                    path.unlink()
            return names

        monkeypatch.setattr(os, "listdir", listdir)
    # it ended, so it is no reason to refuse: the gate goes on and the walk copies; and since a run ended while
    # the copy looked, the copy says so (S5) instead of offering the film command
    assert copy() == 1
    assert "NOT COMPLETE: the pilot ran while its files were being copied" in capsys.readouterr().err
    assert (pilot.film / "audio").is_dir()


@pytest.mark.parametrize("held", [True, False], ids=["locked", "unlocked"])
@pytest.mark.parametrize("text", ["{not json", "", "\xff\xfe\x00 garbage", '{"pid": 1e999}', "[1, 2]"])
def test_what_a_marker_says_is_never_read_to_decide(pilot, capsys, held, text):
    pilot.marker("run-a", locked=held, text=text)
    refused(pilot, capsys, *(["the pilot is running"] if held else ["did not finish", "rerun it"]))


@pytest.mark.parametrize("pid", [os.getpid(), 999_999_999, 10 ** 30, -5, "x", None], ids=str)
def test_the_pid_in_a_marker_decides_nothing_and_a_huge_one_cannot_crash_copy(pilot, capsys, pid):
    import json
    text = json.dumps({"pid": pid, "run": "run-a"})
    pilot.marker("gone", locked=False, text=text)
    refused(pilot, capsys, "did not finish")  # a live pid (this very process) does not make it a run going
    (pilot.work / config.RUNNING_DIR / "gone.json").unlink()
    pilot.marker("going", locked=True, text=text)
    refused(pilot, capsys, "the pilot is running")  # a pid that is not any process does not make it a run gone


@pytest.mark.parametrize("held", [True, False], ids=["locked", "unlocked"])
def test_a_partial_marker_left_by_a_crash_while_writing_is_ignored(pilot, held):
    path = pilot.marker("x", locked=held)
    path.rename(path.with_name("x.json.partial-123"))
    assert copy() == 0


def test_a_file_in_running_that_is_not_json_is_ignored(pilot):
    pilot.marker("x", locked=True).rename(pilot.work / config.RUNNING_DIR / "notes.txt")
    assert copy() == 0


def test_two_copies_looking_at_one_stopped_run_do_not_take_each_other_for_a_run_going(pilot, capsys):
    """The reader asks for a shared lock: another copy's look is no run."""
    path = pilot.marker("run-a", locked=False)
    other = os.open(path, os.O_RDONLY)
    try:
        fcntl.flock(other, fcntl.LOCK_SH | fcntl.LOCK_NB)  # another copy, in this very moment
        err = refused(pilot, capsys, "did not finish")
        assert "is running" not in err
    finally:
        os.close(other)


# --- a disk that cannot lock (E4) and stopped runs that a later run supersedes (E5) ----------------------------

def no_locks(monkeypatch):
    def flock(fd, how):
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(fcntl, "flock", flock)


def test_a_disk_that_cannot_lock_files_makes_copy_say_so_and_name_the_file(pilot, capsys, monkeypatch):
    path = pilot.marker("run-a")
    no_locks(monkeypatch)
    refused(pilot, capsys, "this disk cannot lock files", "can't tell whether run-a.json's run is going",
            f"if none is, delete {path}")


def test_a_marker_older_than_a_finished_report_is_superseded_even_where_locks_do_not_work(pilot, capsys, monkeypatch):
    pilot.marker("run-a", locked=False, age_ns=-1)
    no_locks(monkeypatch)
    assert copy() == 0
    assert "run-a.json is superseded" in capsys.readouterr().out


@pytest.mark.parametrize("age_ns,superseded", [(-1_000_000_000, True), (-1, True), (0, False), (1, False)],
                         ids=["a second older", "1 ns older", "same time", "1 ns newer"])
def test_a_stopped_runs_marker_is_superseded_only_by_a_finished_report_written_after_it(
        pilot, capsys, age_ns, superseded):
    path = pilot.marker("run-a", locked=False, age_ns=age_ns)
    if superseded:
        assert copy() == 0
        out = capsys.readouterr().out
        assert f"{path} is superseded" in out and "safe to delete" in out
        assert path.exists(), "superseded, not deleted"
    else:
        refused(pilot, capsys, "did not finish", f"rerun it: {RERUN}")


def test_a_marker_is_not_superseded_by_a_report_that_says_the_run_stopped(pilot, capsys):
    pilot.report("stopped at visuals: ValueError: boom")
    pilot.marker("run-a", locked=False, age_ns=-1)
    refused(pilot, capsys, "did not finish", "run-a.json was left by a run that was stopped")


def test_a_marker_is_not_superseded_by_a_report_while_another_run_is_going(pilot, capsys):
    pilot.marker("old", locked=False, age_ns=-1)
    pilot.marker("now", locked=True, age_ns=1)
    refused(pilot, capsys, "the pilot is running", "now.json")


# --- run_report.md: the outcome ------------------------------------------------------------------------------

def write_report(pilot, how):
    path = pilot.work / "run_report.md"
    if how == "none":
        path.unlink()
    elif how == "not UTF-8":
        path.write_bytes(b"# Run report\n\n- **Outcome:** finished\n\xff\xfe\n")
    elif how == "no Outcome line":
        path.write_text("# Run report: pilot demo\n\n- **Film:** x\n\n## Costs\n\n- **Outcome:** not in the header\n")
    else:
        pilot.report(how)


@pytest.mark.parametrize("how", ["none", "not UTF-8", "no Outcome line"])
def test_a_missing_unreadable_or_outcomeless_report_is_a_run_that_did_not_finish(pilot, capsys, how):
    write_report(pilot, how)
    refused(pilot, capsys, "there is no readable run_report.md)", f"rerun it: {RERUN}")


@pytest.mark.parametrize("outcome", ["stopped at visuals: RuntimeError: Veo refused", "stopped at setup: KeyboardInterrupt",
                                     "script only"])
def test_a_report_that_says_the_run_stopped_or_made_only_a_script_is_refused_quoting_the_outcome(pilot, capsys, outcome):
    pilot.report(outcome)
    refused(pilot, capsys, f"did not finish ({outcome})", f"rerun it: {RERUN}")


@pytest.mark.parametrize("outcome", ["finished", "finished, QA failed"])
def test_a_finished_run_passes_even_when_its_qa_failed_because_every_asset_was_made(pilot, outcome):
    pilot.report(outcome)
    assert copy() == 0
    assert (pilot.film / "audio").is_dir()


def test_the_outcomes_that_count_as_finished_are_exactly_these_two():
    assert run_report.FINISHED == ("finished", "finished, QA failed")


# --- script.json against run_report.md --------------------------------------------------------------------------

@pytest.mark.parametrize("by_ns,passes", [(-1_000_000_000, True), (-1, True), (0, True), (1, False), (5_000_000, False)],
                         ids=["older", "1 ns older", "same time", "1 ns newer", "newer"])
def test_a_script_edited_after_the_last_finished_run_is_refused(pilot, capsys, by_ns, passes):
    pilot.touch_script(by_ns)
    if passes:
        assert copy() == 0
    else:
        refused(pilot, capsys, "the pilot's script changed after its last finished run", f"rerun it: {RERUN}")


def test_a_missing_script_is_refused_with_the_seed_form_of_the_rerun_that_cannot_buy_veo(pilot, capsys):
    (pilot.work / "script.json").unlink()
    err = refused(pilot, capsys, "script.json is missing", "rerun it: the pilot command that `make` printed",
                  '--brief "<pilot seed folder>/brief.md"', "--style flat --no-ai-video")
    assert RERUN not in err, "without a script a plain rerun would start one from nothing: an outline call"


def test_the_rerun_clause_reads_the_seed_folder_from_the_builds_seed_record(pilot, capsys, monkeypatch, tmp_path):
    """P3-4's record, by config.SEED_FILE: a local constant would not follow it."""
    monkeypatch.setattr(config, "SEED_FILE", "where-it-was-seeded-from")
    (pilot.work / "where-it-was-seeded-from").write_text(f"{tmp_path}/pilot-seed\n")
    (pilot.work / "script.json").unlink()
    refused(pilot, capsys, f'--brief "{tmp_path}/pilot-seed/brief.md" --style flat --no-ai-video')


# --- while the walk runs (S5): the state is taken before the gate -------------------------------------------------

def after_the_gate(monkeypatch, act):
    """`act` runs right after the finished-pilot gate has said yes, before the walk."""
    real = make_pilot.finished_problem

    def gate(*args, **kwargs):
        problem = real(*args, **kwargs)
        assert problem is None, problem
        act()
        return problem

    monkeypatch.setattr(make_pilot, "finished_problem", gate)


def not_complete(pilot, capsys):
    assert copy() == 1
    captured = capsys.readouterr()
    assert "NOT COMPLETE: the pilot ran while its files were being copied" in captured.err
    assert "Now the film" not in captured.out and "python pipeline.py" not in captured.out
    return captured


def test_a_run_that_starts_right_after_the_gate_makes_the_copy_not_complete(pilot, capsys, monkeypatch):
    after_the_gate(monkeypatch, lambda: pilot.marker("late"))
    not_complete(pilot, capsys)
    assert (pilot.film / "audio").is_dir(), "what was carried is whole"


def test_a_run_that_starts_and_ends_right_after_the_gate_makes_the_copy_not_complete(pilot, capsys, monkeypatch):
    after_the_gate(monkeypatch, lambda: pilot.report("finished"))  # a report written again, no marker left
    not_complete(pilot, capsys)


def test_a_stopped_runs_marker_that_goes_during_the_copy_makes_it_not_complete(pilot, capsys, monkeypatch):
    path = pilot.marker("old", locked=False, age_ns=-1)
    after_the_gate(monkeypatch, path.unlink)
    not_complete(pilot, capsys)


def test_markers_and_report_as_they_were_before_the_gate_make_a_complete_copy(pilot, capsys, monkeypatch):
    pilot.marker("old", locked=False, age_ns=-1)
    after_the_gate(monkeypatch, lambda: None)
    assert copy() == 0
    assert "Now the film" in capsys.readouterr().out


# --- real processes: a lock is the point ------------------------------------------------------------------------------

def test_a_real_run_holding_its_marker_blocks_copy_and_kill_minus_9_makes_it_a_stopped_run(pilot, capsys, holders):
    holder = holders(pilot.work)
    [marker] = (pilot.work / config.RUNNING_DIR).glob("*.json")
    assert marker.name == "held-run.json"
    refused(pilot, capsys, "the pilot is running", marker.name)
    holder.kill()  # kill -9: no finally, no atexit, no report
    assert holder.proc.returncode == -signal.SIGKILL
    err = refused(pilot, capsys, "did not finish", str(marker), f"rerun it: {RERUN}")
    assert "is running" not in err and marker.exists()


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP], ids=["SIGTERM", "SIGHUP"])
def test_a_run_ended_by_a_signal_is_a_stopped_run_too(pilot, capsys, holders, sig):
    holder = holders(pilot.work)
    holder.kill(sig)
    refused(pilot, capsys, "did not finish")


def test_E2_a_child_that_outlives_its_killed_parent_does_not_keep_the_run_going(pilot, capsys, holders):
    """The holder starts a real child with close_fds=False; only a descriptor that is not inheritable stays out of it."""
    holder = holders(pilot.work, child=True)
    assert holder.child_pid and holder.alive(holder.child_pid)
    refused(pilot, capsys, "the pilot is running")
    holder.kill()
    assert holder.alive(holder.child_pid), "the child is an orphan, still running"
    err = refused(pilot, capsys, "did not finish")
    assert "is running" not in err


def test_a_stopped_pilot_run_is_rerun_and_then_copy_goes_on_with_the_stale_marker_still_there(world, capsys, holders):
    """The whole sequence with real runs: the pilot finishes; a later run is killed; copy refuses (it is running,
    then it did not finish); the printed rerun finishes (buying nothing); copy now goes ahead, saying the stale
    marker is superseded, and leaves it. The rerun removed only its own marker."""
    out = world.make("1")
    world.run(*world.pilot_argv(out))
    pilot_dir = world.build / "pilot-demo"
    assert make_pilot.main(["copy", "pilot demo", "the film"]) == 0, "a finished pilot, and no marker"
    holder = holders(pilot_dir)
    [stale] = (pilot_dir / config.RUNNING_DIR).glob("*.json")
    assert make_pilot.main(["copy", "pilot demo", "the film"]) == 2
    assert "the pilot is running" in capsys.readouterr().err
    holder.kill()
    assert make_pilot.main(["copy", "pilot demo", "the film"]) == 2
    assert "did not finish" in capsys.readouterr().err
    world.forget()
    world.run(*world.pilot_argv(out))
    assert all(v == [] for v in world.paid().values()), "the rerun bought nothing"
    assert list((pilot_dir / config.RUNNING_DIR).glob("*.json")) == [stale], "the rerun removed only its own marker"
    capsys.readouterr()
    assert make_pilot.main(["copy", "pilot demo", "the film"]) == 0
    assert f"{stale} is superseded" in capsys.readouterr().out
    assert len(load_json(pilot_dir / "manifest.json")["scenes"]) == len(CHAPTERS[1])


# --- S6: a test that fails with a run paused leaves nothing running ---------------------------------------------------

def test_a_failing_test_with_a_paused_run_does_not_leave_the_run_going_into_the_next_test():
    """The world fixture lets every paused provider call go and joins every run it started, at teardown."""
    probe = Path(__file__).with_name("leak_probe_cases.py")
    done = subprocess.run([sys.executable, "-m", "pytest", str(probe), "-q", "-p", "no:cacheprovider", "--no-header",
                           "-p", "no:randomly"], capture_output=True, text=True, timeout=240,
                          cwd=Path(__file__).resolve().parents[1])
    assert "1 failed, 1 passed" in done.stdout, done.stdout[-1500:]
