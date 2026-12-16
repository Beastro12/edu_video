"""Adversary tests for P3-9 (the build remembers whether Veo is allowed).

Written from the spec's invariants and the diff only. Each test runs a sequence the scenario table in
test_veo_record.py does not run. The film fixture, its fakes and its Veo counter (`film.veos`, one entry per
generate_videos request) come from tests/test_veo_record.py.
"""
import os
import re
from pathlib import Path

import pytest
from test_veo_record import OFF, ON, film_fixture, stat_of  # noqa: F401  (film_fixture is the `film` fixture)

import config
import pipeline


def disk_full_on(monkeypatch, name):
    """`_write_text` raises for the file called `name` and works for every other: a full disk at that write."""
    real = pipeline._write_text

    def write(path, text):
        if Path(path).name == name:
            raise OSError("disk full")
        return real(path, text)

    monkeypatch.setattr(pipeline, "_write_text", write)
    return real


def replace_fails_for_the_record(monkeypatch):
    """The failure comes inside `atomic_output`, after the temp file is written: os.replace raises for the record."""
    real = os.replace

    def replace(src, dst, *args, **kwargs):
        if Path(dst).name == config.VEO_FILE:
            raise OSError("disk full")
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)


def outcome(film) -> str:
    return re.search(r"^- \*\*Outcome:\*\* (.*)$", film.report(), flags=re.M).group(1)


def lost(film, capsys, *argv):
    """A run whose record write fails: it exits 1 with one message on stderr and no traceback, and stops in
    the script stage before get_script. Returns the message."""
    with pytest.raises(SystemExit) as stop:
        film.run(*argv)
    assert stop.value.code == 1
    err = capsys.readouterr().err
    assert "Traceback" not in err and len(err.strip().splitlines()) == 1, "one line, no traceback"
    message = err.strip()
    assert err.count(message) == 1, "the message is printed once"
    assert not (film.work / "script.json").exists(), "it stopped before get_script"
    assert film.veos == [] and film.images == []
    assert outcome(film).startswith("stopped at script: RecordNotSaved") and "rerun with" in outcome(film)
    return message


# Row 1, 1b, 2, 3 of the fix spec: the write of the record fails; the choice exists nowhere, and the run says so.
@pytest.mark.parametrize("before, flag, choice, still", [
    (None, "--no-ai-video", "off", None),                  # row 1
    (None, "--ai-video", "on", None),                      # row 1b
    (ON, "--no-ai-video", "off", "on"),                    # row 2
    (OFF, "--ai-video", "on", "off"),                      # row 3
], ids=["1-none-no-ai-video", "1b-none-ai-video", "2-on-no-ai-video", "3-off-ai-video"])
@pytest.mark.parametrize("where", ["write", "replace"], ids=["write-fails", "atomic-replace-fails"])
def test_adv_1_a_record_that_cannot_be_written_stops_the_run_and_says_the_choice_was_not_saved(
        film, capsys, monkeypatch, before, flag, choice, still, where):
    """The adversary's finding: --no-ai-video, the write of the record fails (full disk); the run bought
    nothing, and a rerun with no flag was on by default with no word. Now the failed run names the loss and
    the flag to retype, keeps the old record whole, and leaves no half file."""
    if before is not None:
        path = film.set_record(before)
        was = stat_of(path)
    if where == "write":
        disk_full_on(monkeypatch, config.VEO_FILE)
    else:
        replace_fails_for_the_record(monkeypatch)

    message = lost(film, capsys, flag)

    assert message.startswith(f"your Veo choice ({choice}) was NOT saved; rerun with {flag}")
    assert (f"; the build still says {still}" in message) == (still is not None)
    assert str(film.work / config.VEO_FILE) in message and "OSError: disk full" in message
    if before is None:
        assert film.record() is None
    else:
        assert stat_of(film.work / config.VEO_FILE) == was, "the old record is whole (bytes and mtime)"
    assert not list(film.work.glob("*.partial*")), "no half file is left"


def test_adv_1_the_message_is_cut_at_300_characters_in_the_report_but_the_binding_parts_come_first(film, monkeypatch):
    """E2: the parts that matter are first, so a long OSError text can't push them out of the report."""
    real = pipeline._write_text
    monkeypatch.setattr(pipeline, "_write_text", lambda path, text: (_ for _ in ()).throw(OSError("x" * 600))
                        if Path(path).name == config.VEO_FILE else real(path, text))

    with pytest.raises(SystemExit):
        film.run("--no-ai-video")

    line = outcome(film)
    assert len(line) < 400 and "was NOT saved; rerun with --no-ai-video" in line


# Row 4: the style write fails after the record was written: the record is first, so the choice is not lost.
def test_adv_1_a_failed_style_write_cannot_cost_the_veo_choice(film, monkeypatch):
    disk_full_on(monkeypatch, config.STYLE_FILE)

    with pytest.raises(OSError, match="disk full"):
        film.run("--no-ai-video")

    assert film.record() == OFF, "written before the style"
    assert film.veos == [] and not (film.work / config.STYLE_FILE).exists()


# Row 5: a run that needs no write attempts none, so a failing disk changes nothing for it.
@pytest.mark.parametrize("before, flag, veos", [
    (None, None, 2),                  # on by default: nothing to write
    (OFF, "--no-ai-video", 0),        # unchanged
    (ON, "--ai-video", 2),            # unchanged
], ids=["none-no-flag", "off-no-ai-video", "on-ai-video"])
def test_adv_1_a_run_that_needs_no_write_is_untouched_by_a_failing_record_write(film, monkeypatch, before, flag, veos):
    if before is not None:
        path = film.set_record(before)
        was = stat_of(path)
    disk_full_on(monkeypatch, config.VEO_FILE)

    film.run(*([flag] if flag else []))

    assert len(film.veos) == veos
    assert film.record() == before
    if before is not None:
        assert stat_of(film.work / config.VEO_FILE) == was


# Row 6: documented behaviour, not a defect to fix here.
def test_adv_1_after_a_lost_record_a_rerun_with_no_flag_is_on_by_default_as_spec_p3_9_says(film, capsys, monkeypatch):
    # D35's known limit: with no record the default (on) applies; this is what lets a change of the default
    # reach builds made before the record existed. The failed run above says what to retype; this one is the
    # person who did not.
    real = disk_full_on(monkeypatch, config.VEO_FILE)
    lost(film, capsys, "--no-ai-video")
    monkeypatch.setattr(pipeline, "_write_text", real)

    film.run()

    assert len(film.veos) == 2 and film.record() is None


@pytest.mark.parametrize("name, text", [
    ("trailing-spaces", b"off  \n"),
    ("crlf", b"off\r\n"),
    ("bom", b"\xef\xbb\xbfoff\n"),
    ("upper", b"OFF\n"),
    ("empty", b""),
    ("two-words", b"off\non\n"),
    ("nul", b"off\x00\n"),
    ("cyrillic-o", "оff\n".encode()),
    ("zero-width-tail", "off​\n".encode()),
    ("on-but-hand-typed", b"On\n"),
], ids=lambda v: v if isinstance(v, str) else None)
def test_adv_2_a_hand_edited_record_is_read_as_off_or_refused_and_never_as_on(film, name, text):
    """Invariant (spec P3-9 design: `_recorded_veo` reads "on" or "off", anything else is a usage error that
    names the file, and nothing is written): a hand-edited record never turns into "on", and no run that
    says nothing (or says --no-ai-video) requests Veo. Accepted forms (spaces, CRLF) mean off and the record
    is not rewritten; every other form is an argparse error (exit 2) with no Veo request and no change to the file."""
    path = film.set_record(text)
    before = stat_of(path)

    if name in ("trailing-spaces", "crlf"):
        film.run()
        assert film.veos == [], f"{name!r} is off: a rerun with no flag must make 0 Veo requests"
        assert stat_of(path) == before, "an accepted, unchanged record is never rewritten"
    else:
        with pytest.raises(SystemExit) as stop:
            film.run()
        assert stop.value.code == 2, f"{name!r} must be a usage error, not a run"
        assert film.veos == [], f"{name!r} must not reach Veo"
        assert stat_of(path) == before, f"{name!r}: the file is left as the person wrote it"


def test_adv_3_a_record_that_is_a_link_to_another_builds_record_is_never_written_through(film):
    """Invariant (spec P3-9: each build records its own choice): build/<slug>/ai_video that is a symlink to
    another build's record. A `--no-ai-video` run in this build must not change the other build's record, and
    a later `--ai-video` run in this build must not either. The link itself is replaced by this build's own file.
    The printed line may say the link's text was "on", but the other build's bytes and mtime stay as they were."""
    other_dir = Path(config.BUILD_DIR) / "other"
    other = other_dir / config.VEO_FILE
    other_dir.mkdir(parents=True)
    other.write_text(ON)
    other_before = stat_of(other)
    film.work.mkdir(parents=True)
    (film.work / config.VEO_FILE).symlink_to(other)

    film.run("--no-ai-video")

    assert stat_of(other) == other_before, "another build's record is not changed by an off run here"
    assert not (film.work / config.VEO_FILE).is_symlink() and film.record() == OFF, "this build has its own file: off"
    assert film.veos == []

    film.run("--ai-video")

    assert stat_of(other) == other_before, "another build's record is not changed by an on run here either"
    assert film.record() == ON and len(film.veos) == 2, "the explicit --ai-video is what buys Veo here"
