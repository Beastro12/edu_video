"""P3-8: the run report says what the first live runs need to be judged from: how hard the levelling
worked (an Audio section), how many attempts each still took, how close each QA check came to its limit
(a Margin column) and what the run was estimated to cost against what its ledger says.

Faked runs in the style of test_run_report.py: no network, FFmpeg's picture work stood in for, but the
narration levelling and the master's reading are the real code (assembly.voice_gain / master_level) with a
faked meter, so what the report shows is what assembly told the run (E1: assembly.level_observer)."""
import json
import math
import re
import signal
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import fake_ffmpeg
from test_run_report import (
    REAL_GET_SCRIPT,
    a_scene,
    field,
    ledger_lines,
    make_film,
    raising,
    rows,
    sections,
    stub_assembly,
    touch,
)

import assembly
import config
import ledger
import pipeline
import qa
import run_report
from agents import image_agent, still_critic, voice
from utils import save_json

# --- a film whose levels come from a faked meter ---------------------------------------------------------

LIMITER_EATS = {}  # (not used by the fixture; see Meter)


class Meter:
    """What the faked loudness meter says about each scene's narration, by scene id. A scene is
    (loudness LUFS, true peak dBTP, LU the limiter eats): the limited result reads `loudness + gain - eats`."""

    QUIET = (-24.0, -30.0, 0.0)   # gain +6.0, peak far under the ceiling: not limited
    BOOSTED = (-24.0, -3.0, 1.2)  # limited; the correction reaches the target with 1.2 dB more gain than linear
    OFF = (-24.0, -3.0, 4.5)      # limited; the cap stops the correction 1.5 LU short of the target

    def __init__(self):
        self.scenes: dict[int, tuple[float, float, float]] = {}
        self.film = (-20.0, -10.0)  # the pre-master mix: gain +4.0, peak far under the master's ceiling
        self.readings = []

    def read_level(self, narration, graph):
        scene = int(re.search(r"fit(\d+)", graph).group(1))
        loudness, peak, eats = self.scenes.get(scene, self.QUIET)
        self.readings.append(scene)
        if "alimiter" in graph:
            gain = float(re.search(r"volume=(-?[\d.]+)dB", graph).group(1))
            return round(loudness + gain - eats, 2), peak
        return loudness, peak

    def read_film(self, narrated, bed, graph):
        self.readings.append("master")
        return self.film


def levelled_clip(visual, narration, out_dir, kind, scene_id, *rest):
    """pipeline.build_scene_clip with FFmpeg stood in for and the real levelling: voice_gain's reading is kept in
    `level_*.json` next to the clip as in a real build, so a rerun finds it there."""
    out_dir.mkdir(parents=True, exist_ok=True)
    assembly.voice_gain(narration, "lead", f"fit{scene_id}", out_dir, scene_id)
    return touch(out_dir / f"clip_{scene_id}.mp4")


def levelled_master(narrated, bed, out):
    assembly.master_level(narrated, bed)
    return touch(out)


@pytest.fixture
def film(monkeypatch, tmp_path, media):
    stub_assembly(monkeypatch)
    state = make_film(monkeypatch, tmp_path, media)
    state.meter = Meter()
    monkeypatch.setattr(assembly, "_read_level", state.meter.read_level)
    monkeypatch.setattr(assembly, "_read_film", state.meter.read_film)
    monkeypatch.setattr(assembly, "video_duration", lambda path: 90.0)
    monkeypatch.setattr(pipeline, "build_scene_clip", levelled_clip)
    monkeypatch.setattr(pipeline, "add_music", levelled_master)
    state.script["scenes"] = [a_scene(1, "still", "picture one"), a_scene(2, "still", "picture two"),
                              a_scene(3, "manim", "diagram three")]
    state.sec = lambda: sections(state.report())
    return state


def lines_of(section: str) -> list[str]:
    """The section's non-empty lines, a list item's bullet taken off."""
    return [line.removeprefix("- ") for line in section.strip().splitlines() if line]


# --- 1-4. the Audio section ---------------------------------------------------------------------------------

def test_a_run_with_no_narration_limited_says_so_and_names_the_master(film):
    film.run()
    audio = film.sec()["Audio"]
    assert lines_of(audio) == [
        "Narrations limited: 0 of 3.",
        "Off target by more than 0.5 LU: none. A narration that is not limited is taken as on target: its level is "
        "set, not measured.",
        "Master: gain +4.00 dB, limiter no, levelled to -16 LUFS (target -16)."], "no boost line when nothing is limited"
    assert sorted(film.meter.readings, key=str) == [1, 2, 3, "master"], "each narration and the film were read once"


def test_the_largest_boost_is_the_gain_over_the_linear_gain_and_names_its_scene(film):
    film.meter.scenes = {2: Meter.BOOSTED}
    film.run()
    audio = lines_of(film.sec()["Audio"])
    assert audio[0] == "Narrations limited: 1 of 3."
    assert audio[1] == "Largest make-up boost: +1.2 dB of the +3 dB cap (scene 2)."
    assert audio[2].startswith("Off target by more than 0.5 LU: none.")
    levels = json.loads(next((film.work / "clips").glob("level_*.json")).read_text())  # the file is what it was
    assert {"measured_lufs", "true_peak_dbtp", "gain_db", "limited", "levelled_lufs"} <= set(levels)


def test_the_boost_is_over_the_linear_gain_not_the_gain_itself(film):
    """A scene at -24 LUFS needs +6.0 dB anyway; +7.2 dB of gain is a 1.2 dB boost. Mutation: gain_db alone."""
    film.meter.scenes = {1: Meter.BOOSTED}
    film.run()
    boost = lines_of(film.sec()["Audio"])[1]
    assert "+1.2 dB" in boost and "7.2" not in boost


def test_a_narration_the_limiter_could_not_bring_to_target_is_listed_with_its_level(film):
    film.meter.scenes = {1: Meter.BOOSTED, 3: Meter.OFF}
    film.run()
    audio = lines_of(film.sec()["Audio"])
    assert audio[0] == "Narrations limited: 2 of 3."
    assert audio[1] == "Largest make-up boost: +3 dB of the +3 dB cap (scene 3)."
    assert audio[2].startswith("Off target by more than 0.5 LU: 3 (-19.5 LUFS).")


def test_a_rerun_with_every_clip_cached_reports_the_same_numbers_without_reading_again(film):
    film.meter.scenes = {1: Meter.BOOSTED, 2: Meter.OFF}
    film.run()
    first = film.sec()["Audio"]
    reads = list(film.meter.readings)
    assert first.strip() and "Narrations limited: 2 of 3" in first

    film.run()
    assert film.sec()["Audio"] == first, "the levels come back from level_*.json and master_level.json"
    assert film.meter.readings == reads, "and the meter is not asked again"
    assert len(list((film.work / "clips").glob("level_*.json"))) == 3


def test_a_level_file_that_cannot_be_read_is_read_again_and_the_fresh_reading_is_counted(film):
    film.meter.scenes = {1: Meter.BOOSTED}
    film.run()
    first = film.sec()["Audio"]
    for path in (film.work / "clips").glob("level_*.json"):
        if json.loads(path.read_text())["limited"]:
            path.write_text("{truncated")
    film.meter.readings.clear()
    film.run()
    assert film.meter.readings == [1, 1, 1], "the unreadable file is read again: once, then twice for the limiter"
    assert film.sec()["Audio"] == first


def test_a_kept_level_that_lacks_a_field_shows_unknown_and_never_raises(film):
    """An older or hand-edited level file: the report says unknown (D26) and the run is not affected."""
    film.run()
    for path in (film.work / "clips").glob("level_*.json"):
        found = json.loads(path.read_text())
        found.update(limited=True)
        del found["measured_lufs"], found["levelled_lufs"]
        save_json(path, found)
    film.run()
    audio = film.sec()["Audio"]
    assert "Narrations limited: 3 of 3." in audio
    assert "Largest make-up boost: unknown; unknown for scenes 1, 2, 3." in audio
    assert "no levelled reading for scenes 1, 2, 3" in audio
    assert field(film.sec()["header"], "Outcome") == "finished"


def test_the_numbers_of_the_spec_row_with_a_canned_decision():
    """1 of 3 limited, a 1.2 dB boost, one narration 1.5 LU off (row 2 of the state table), from decisions as
    assembly's _level_decision returns them."""
    work = Path("unused")
    run = run_report.Run(work, "r", "t", None, None, True)
    run.observe_level("voice", 1, {"measured_lufs": -20.0, "true_peak_dbtp": -9.0, "gain_db": 2.0, "limited": False,
                                   "levelled_lufs": -18.0})
    run.observe_level("voice", 2, {"measured_lufs": -24.0, "true_peak_dbtp": -3.0, "gain_db": 7.2, "limited": True,
                                   "levelled_lufs": -19.5})
    run.observe_level("voice", 3, {"measured_lufs": -22.0, "true_peak_dbtp": -9.0, "gain_db": 4.0, "limited": False,
                                   "levelled_lufs": -18.0})
    assert run._audio_lines([SimpleNamespace(id=i) for i in (1, 2, 3)])[:3] == [
        "Narrations limited: 1 of 3.",
        "Largest make-up boost: +1.2 dB of the +3 dB cap (scene 2).",
        "Off target by more than 0.5 LU: 2 (-19.5 LUFS). A narration that is not limited is taken as on target: "
        "its level is set, not measured."]


def decision(measured, limited=False, levelled=None, gain=0.0):
    return {"measured_lufs": measured, "true_peak_dbtp": -9.0, "gain_db": gain, "limited": limited,
            "levelled_lufs": measured if levelled is None else levelled}


def audio_of(*decisions):
    run = run_report.Run(Path("unused"), "r", "t", None, None, True)
    for i, d in enumerate(decisions, start=1):
        run.observe_level("voice", i, d)
    return run._audio_lines([SimpleNamespace(id=i) for i in range(1, len(decisions) + 1)])


def test_silent_narrations_are_listed_on_their_own_line_and_are_not_off_target():
    """S1: a narration at or under SILENT_LUFS is left alone by _level_decision, so it is no miss of the target and
    the 'taken as on target' sentence stays true. Two of them; neither is counted as limited; no boost line."""
    lines = audio_of(decision(-20.0, levelled=-18.0, gain=2.0), decision(-70.0), decision(-69.5), decision(-24.0, levelled=-18.0, gain=6.0))
    assert lines[:4] == [
        "Narrations limited: 0 of 4.",
        "Off target by more than 0.5 LU: none. A narration that is not limited is taken as on target: its level is set, "
        "not measured.",
        "Silent (left as is): scenes 2, 3.",
        "Master: not reached."]


@pytest.mark.parametrize("measured, silent", [(-69.0, True), (-69.01, True), (-68.9, False), (-70.0, True)])
def test_the_silence_boundary_is_the_one_level_decision_uses(measured, silent):
    """The guard in assembly is `loudness > SILENT_LUFS`: exactly -69.0 is silent, -68.9 is not. Mutation: `<`."""
    assert assembly.SILENT_LUFS == -69.0
    lines = audio_of(decision(measured, levelled=-70.0 if silent else -20.0))  # a reading that is a miss if it counts
    assert ("Silent (left as is): scenes 1." in lines) is silent
    assert lines[1].startswith("Off target by more than 0.5 LU: " + ("none." if silent else "1 (-20 LUFS)."))


def test_a_missing_or_non_finite_measurement_is_never_silent():
    lines = audio_of({"gain_db": 0.0, "limited": False, "levelled_lufs": -70.0},
                     {"measured_lufs": math.nan, "limited": False, "levelled_lufs": -70.0})
    assert "Off target by more than 0.5 LU: 1 (-70 LUFS), 2 (-70 LUFS)." in lines[1]
    assert not [line for line in lines if line.startswith("Silent")]


def test_a_silent_narration_in_a_run_and_again_from_its_kept_level_file(film):
    film.meter.scenes = {2: (-70.0, -90.0, 0.0), 3: (-70.0, -90.0, 0.0)}
    film.run()
    first = lines_of(film.sec()["Audio"])
    assert first[0] == "Narrations limited: 0 of 3."
    assert "Silent (left as is): scenes 2, 3." in first and first[1].startswith("Off target by more than 0.5 LU: none.")
    assert not any("Largest make-up boost" in line for line in first)
    reads = list(film.meter.readings)
    film.run()  # every level now comes from level_*.json
    assert film.meter.readings == reads and lines_of(film.sec()["Audio"]) == first


def test_no_silent_line_when_nothing_is_silent(film):
    film.run()
    assert "Silent" not in film.sec()["Audio"]


def test_two_scenes_with_one_narration_are_two_narrations(film):
    """voice.cache_path hashes only the text, so two scenes that say the same thing share one file (E2): the
    report counts scenes, and n is the scene count."""
    for scene in film.script["scenes"]:
        scene["narration"] = "Same words in every scene."
    film.run()
    assert len({r[1] for r in rows(film.sec()["Scenes"])}) == 3
    assert len(list((film.work / "audio").glob("*.mp3"))) == 1, "one narration file for three scenes"
    assert lines_of(film.sec()["Audio"])[0] == "Narrations limited: 0 of 3."
    assert film.meter.readings.count(1) == film.meter.readings.count(2) == film.meter.readings.count(3) == 1


def test_scene_ids_reach_the_observer_through_the_real_clip_builder_cached_or_not(tmp_path, monkeypatch):
    """E1: build_scene_clip -> scene_audio_filter -> voice_gain carry the scene id to the observer, on the fresh
    and the kept path, and two scenes with one narration file are told apart (E2). Mutation: scene_id dropped."""
    monkeypatch.setattr(assembly, "run", fake_ffmpeg)
    monkeypatch.setattr(assembly, "duration", lambda p: 3.0)
    heard = []
    monkeypatch.setattr(assembly, "level_observer", lambda kind, scene, decision: heard.append((kind, scene, decision)))
    visual, narr = tmp_path / "v.bin", tmp_path / "n.bin"
    visual.write_bytes(b"picture")
    narr.write_bytes(b"narration")
    for scene in (7, 8):
        assembly.build_scene_clip(visual, narr, tmp_path / "clips", "manim", scene)
    assembly.build_scene_clip(visual, narr, tmp_path / "clips", "manim", 7)  # the clip is cached: voice_gain still runs
    assert [(kind, scene) for kind, scene, _ in heard] == [("voice", 7), ("voice", 8), ("voice", 7)]
    assert all(d["limited"] is False and d["measured_lufs"] == -24.0 for _, _, d in heard)
    assert len(list((tmp_path / "clips").glob("level_*.json"))) == 1, "one reading, kept: the narration is the same"


def test_a_scene_without_an_id_is_not_reported_as_one(tmp_path, monkeypatch):
    """voice_gain called on its own (scene_id=None): the observer hears it, the run keeps nothing under a made-up id."""
    monkeypatch.setattr(assembly, "run", fake_ffmpeg)
    narr = tmp_path / "n.bin"
    narr.write_bytes(b"narration")
    run = run_report.Run(tmp_path, "r", "t", None, None, True)
    monkeypatch.setattr(assembly, "level_observer", run.observe_level)
    assembly.voice_gain(narr, "lead", "fit", tmp_path)
    assert run.voice_levels == {}


# --- 12. the hook outside a run, and its life inside one -------------------------------------------------------

def test_the_hook_called_outside_recording_has_no_effect_and_no_error(tmp_path, monkeypatch):
    monkeypatch.setattr(assembly, "run", fake_ffmpeg)
    narr = tmp_path / "n.bin"
    narr.write_bytes(b"narration")
    assert assembly.level_observer is None
    assembly.voice_gain(narr, "lead", "fit", tmp_path / "a", 1)  # no run is listening
    assembly._observe("master", None, {"gain_db": 1.0})


def test_the_observer_lives_exactly_as_long_as_the_run_and_a_late_decision_is_nobodys(tmp_path):
    """Mutation: the observer left set after the run, which then collects a later film's levels."""
    work = tmp_path / "build" / "a-film"
    with run_report.recording(work, "A film", None, None, allow_veo=True) as run:
        assert assembly.level_observer is not None
        assembly._observe("voice", 1, {"gain_db": 1.0, "limited": False})
    assert assembly.level_observer is None
    assembly._observe("voice", 2, {"gain_db": 9.0, "limited": True})  # a later film, outside any run
    assert set(run.voice_levels) == {1}
    with pytest.raises(RuntimeError), run_report.recording(work, "A film", None, None, allow_veo=True) as run2:
        assert run2.voice_levels == {}, "a new run starts with none of the earlier run's levels"
        raise RuntimeError("boom")
    assert assembly.level_observer is None, "cleared when the run ends in an error too"


def test_an_observer_that_raises_cannot_stop_a_film(tmp_path, monkeypatch):
    monkeypatch.setattr(assembly, "run", fake_ffmpeg)
    monkeypatch.setattr(assembly, "level_observer", raising(RuntimeError("the report is broken")))
    narr = tmp_path / "n.bin"
    narr.write_bytes(b"narration")
    assert assembly.voice_gain(narr, "lead", "fit", tmp_path, 1)[1] is False


# --- 6/8. where the Audio section is not reached ------------------------------------------------------------------

def test_a_stop_in_the_script_stage_leaves_audio_scenes_and_qa_not_reached_but_the_estimate_is_written(film, monkeypatch):
    monkeypatch.setattr(pipeline, "get_script", raising(RuntimeError("the script call went down")))
    with pytest.raises(RuntimeError):
        film.run()
    sec = film.sec()
    assert "Not reached" in sec["Audio"] and "Not reached" in sec["Scenes"] and sec["QA"].strip() == "Not run."
    assert re.search(r"^Estimate at start: €\d+\.\d{3} \(worst €\d+\.\d{3}\); this run's ledger: €0\.000", sec["Costs"], re.M)


def test_a_stop_while_the_scene_clips_are_being_built_shows_no_audio_levels(film, monkeypatch):
    """The run read levels for two scenes and stopped on the third: its clips stage did not finish, so what the
    narrations got is not a report of a whole film (E3)."""
    def stop_on_three(visual, narration, out_dir, kind, scene_id, *rest):
        if scene_id == 3:
            raise RuntimeError("ffmpeg went down")
        return levelled_clip(visual, narration, out_dir, kind, scene_id, *rest)

    monkeypatch.setattr(pipeline, "build_scene_clip", stop_on_three)
    with pytest.raises(RuntimeError, match="ffmpeg"):
        film.run()
    assert film.sec()["Audio"].strip() == "Not reached: this run built no scene clips."


def test_script_only_leaves_the_audio_not_reached_and_writes_the_estimate(film):
    film.run("--script-only")
    sec = film.sec()
    assert sec["Audio"].strip().startswith("Not reached")
    assert "Estimate at start: €" in sec["Costs"]


def test_a_stale_master_level_file_is_not_the_film_of_this_run(film, monkeypatch):
    """E3/E10: a run that stops before add_music says `Master: not reached` even though an earlier run left
    master_level.json (it is never read for the report)."""
    film.run()
    assert "Master: gain +4.00 dB" in film.sec()["Audio"]
    assert (film.work / "master_level.json").exists()
    monkeypatch.setattr(pipeline, "crossfade_concat", raising(RuntimeError("the crossfades went down")))
    with pytest.raises(RuntimeError):
        film.run()
    audio = film.sec()["Audio"]
    assert "Narrations limited: 0 of 3." in audio and "Master: not reached." in audio
    assert "gain +4.00" not in audio


# --- 2/5. attempts per still ---------------------------------------------------------------------------------------

def attempts_film(film, monkeypatch, verdicts: dict[int, list[bool]]):
    """Three stills whose reviews answer from `verdicts` (by scene id, in order); 1 + 2 attempts each at most."""
    monkeypatch.setattr(config, "STILL_REVIEW_RETRIES", 2)
    film.script["scenes"] = [a_scene(1, "still", "picture one"), a_scene(2, "still", "picture two"),
                             a_scene(3, "still", "picture three"), a_scene(4, "manim", "diagram four")]
    asked = {i: 0 for i in verdicts}

    def review(scene, still):
        i = scene["id"]
        ok = verdicts[i][asked[i]]
        asked[i] += 1
        return {"ok": ok, "problems": [] if ok else [f"problem {i}"]}

    monkeypatch.setattr(still_critic, "review", review)


def test_each_still_says_which_attempt_was_accepted_and_the_summary_counts_them(film, monkeypatch):
    attempts_film(film, monkeypatch, {1: [True], 2: [False, True], 3: [False, False, False]})
    film.run()
    scenes = film.sec()["Scenes"]
    notes = [r[4] for r in rows(scenes)]
    assert notes[0] == "still: accepted on attempt 1 of 3"
    assert notes[1] == "still: accepted on attempt 2 of 3"
    assert notes[2].startswith("still rejected 3 times: problem 3"), "the existing wording, said once"
    assert notes[2].count("rejected") == 1
    assert notes[3] == ""
    assert ("Still attempts: 6 for 3 stills (most: 3, scene 3). Counted from the decision logs, which may also hold "
            "attempts of earlier runs.") in scenes


def test_a_log_that_cannot_be_read_is_said_and_left_out_of_the_count(film, monkeypatch):
    """Row 5: one accepted on attempt 2, one rejected 3 times, one log unreadable. Mutation: the unreadable one counted."""
    attempts_film(film, monkeypatch, {1: [False, True], 2: [False, False, False], 3: [True]})
    real = pipeline.metadata.write_metadata

    def damage_a_log(work):
        manifest = json.loads((work / "manifest.json").read_text())
        (work / manifest["scenes"][2]["still_review"]).write_text("{not json")
        return real(work)

    monkeypatch.setattr(pipeline.metadata, "write_metadata", damage_a_log)
    film.run()
    scenes = film.sec()["Scenes"]
    notes = [r[4] for r in rows(scenes)]
    assert notes[0] == "still: accepted on attempt 2 of 3"
    assert notes[1].startswith("still rejected 3 times")
    assert notes[2] == "reason unreadable (JSONDecodeError)"
    assert "Still attempts: 5 for 2 stills (most: 3, scene 2) (1 unreadable)." in scenes


def test_a_rejected_still_with_no_other_reason_still_says_how_many_times(film, monkeypatch):
    attempts_film(film, monkeypatch, {1: [True], 2: [True], 3: [False, False, False]})
    real = pipeline.metadata.write_metadata

    def key_removed(work):  # by the time the report is made the image model is not there, so the reason is that
        monkeypatch.setattr(config, "GOOGLE_API_KEY", None)
        return real(work)

    monkeypatch.setattr(pipeline.metadata, "write_metadata", key_removed)
    film.run()
    note = rows(film.sec()["Scenes"])[2][4]
    assert note == "no image model (no GOOGLE_API_KEY); still: rejected 3 times"


def test_two_scenes_that_share_one_picture_share_one_log_and_it_is_counted_once(film, monkeypatch):
    attempts_film(film, monkeypatch, {1: [False, True], 3: [True]})
    film.script["scenes"][1].update(visual_description="picture one", concept="c1")  # scene 2 is scene 1's picture
    film.run()
    scenes = film.sec()["Scenes"]
    assert [r[4] for r in rows(scenes)][:2] == ["still: accepted on attempt 2 of 3"] * 2
    assert "Still attempts: 3 for 2 stills (most: 2, scene 1)" in scenes


def test_without_an_image_model_there_are_no_attempts_to_count(film, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_API_KEY", None)
    film.run()
    assert "Still attempts: none." in film.sec()["Scenes"]
    assert [r[4] for r in rows(film.sec()["Scenes"])][0].startswith("no image model")


def test_a_veo_scene_with_a_stale_review_log_is_not_counted(film):
    """E4/E10: only scenes whose manifest row carries `still_review` count; scene 1 used Veo, and an earlier run's
    review log for its picture is on disk."""
    film.script["scenes"] = [a_scene(1, "ai_video", "veo picture"), a_scene(2, "still", "picture two")]
    visuals = film.work / "visuals"
    stale = image_agent.review_path(film.script["scenes"][0], visuals)
    save_json(stale, {"accepted": "gone.png", "done": True,
                      "attempts": [{"still": "a.png", "ok": False, "problems": ["x"]},
                                   {"still": "gone.png", "ok": True, "problems": []}]})
    film.run()
    scenes = film.sec()["Scenes"]
    assert [r[3] for r in rows(scenes)] == ["ai", "still"]
    assert rows(scenes)[0][4] == "", "the Veo scene carries no still note"
    assert "Still attempts: 1 for 1 stills (most: 1, scene 2)" in scenes


def test_attempts_are_counted_from_the_logs_on_disk_which_may_hold_earlier_runs(film, monkeypatch):
    """A rerun that buys nothing still reports the attempts the log holds (the decision of an earlier run)."""
    attempts_film(film, monkeypatch, {1: [False, True], 2: [True], 3: [True]})
    film.run()
    first = [r[4] for r in rows(film.sec()["Scenes"])]
    film.run()
    assert [r[4] for r in rows(film.sec()["Scenes"])] == first
    assert "decision logs, which may also hold attempts of earlier runs" in film.sec()["Scenes"]


# --- 4. the estimate against the ledger -----------------------------------------------------------------------------

def estimate_line(costs: str) -> str:
    return next(line for line in costs.splitlines() if line.startswith("Estimate at start"))


def test_the_estimate_is_what_the_estimate_flag_says_and_is_set_against_this_runs_ledger(film):
    """The same arguments as `--estimate`: the numbers are those of pipeline.estimate_cost for this build before it."""
    typical = sum(pipeline.estimate_cost(config.DEFAULT_MINUTES, film.work, True, False).values())
    worst = sum(pipeline.estimate_cost(config.DEFAULT_MINUTES, film.work, True, False, worst_case=True).values())
    film.run()
    costs = film.sec()["Costs"]
    spent = sum(e["est_cost_eur"] for e in ledger_lines())
    pct = round((spent - typical) / typical * 100)
    sign = "+" if pct >= 0 else "−"
    assert estimate_line(costs) == (f"Estimate at start: €{typical:.3f} (worst €{worst:.3f}); this run's ledger: "
                                    f"€{spent:.3f} ({sign}{abs(pct)}% of the estimate).")


def test_the_estimate_is_made_with_the_arguments_estimate_would_use(film, monkeypatch, tmp_path):
    brief = tmp_path / "brief.md"
    brief.write_text("# Facts\n\n## Sources\n- [A paper](https://example.org/a)\n", encoding="utf-8")
    seen = []
    real = pipeline.estimate_cost

    def spy(minutes, work, allow_veo, skip_critic, worst_case=False, retry_failed=False, brief=None, seed=None):
        seen.append((minutes, work, allow_veo, skip_critic, worst_case, retry_failed, brief, seed))
        return real(minutes, work, allow_veo, skip_critic, worst_case, retry_failed, brief, seed)

    monkeypatch.setattr(pipeline, "estimate_cost", spy)
    for flags in (["--minutes", "12", "--skip-critic", "--retry-failed", "--no-ai-video", "--brief", str(brief)],
                  ["--minutes", "7"]):
        seen.clear()
        film.run("--estimate", *flags)
        wanted = list(seen)
        seen.clear()
        film.run(*flags)
        assert seen == wanted and [x[4] for x in seen] == [False, True], "typical and worst, with what --estimate passes"
        assert seen[0][0] in (12.0, 7.0) and seen[0][1] == film.work
        # The film fixture's get_script is a fake that never stamps, so the kept brief.md is left without its brief.key,
        # a state the pipeline never makes (P1-23 E1 refuses it). Drop it: the next pass is a run without a brief.
        (film.work / "brief.md").unlink(missing_ok=True)


def test_the_estimate_is_made_before_anything_of_the_script_stage(film, monkeypatch):
    """Mutation: the estimate after the script stage. It is first: before the Veo record, the seed and the script."""
    order = []
    real = pipeline.estimate_cost
    monkeypatch.setattr(pipeline, "estimate_cost", lambda *a, **k: order.append("estimate") or real(*a, **k))
    monkeypatch.setattr(pipeline, "_record_veo", lambda *a: order.append("record veo"))
    real_get = pipeline.get_script
    monkeypatch.setattr(pipeline, "get_script", lambda *a, **k: order.append("script") or real_get(*a, **k))
    film.run("--no-ai-video")
    assert order[:2] == ["estimate", "estimate"] and order[2:] == ["record veo", "script"]


def test_a_script_stage_that_stops_still_reports_the_estimate_that_was_made_before_it(film, monkeypatch):
    """Row 6: if the estimate were made after the script stage, a stop there would have none."""
    monkeypatch.setattr(pipeline, "get_script", raising(RuntimeError("down")))
    with pytest.raises(RuntimeError):
        film.run()
    assert re.fullmatch(r"Estimate at start: €\d+\.\d{3} \(worst €\d+\.\d{3}\); this run's ledger: €0\.000 "
                        r"\(−100% of the estimate\)\.", estimate_line(film.sec()["Costs"]))


def test_the_estimate_buys_nothing_and_writes_nothing(film, monkeypatch):
    """D34/D35: free. At the moment it is made the build holds only the run's marker, and the ledger is empty."""
    seen = []
    real = pipeline.estimate_cost

    def watch(*a, **k):
        seen.append(sorted(str(p.relative_to(film.work)) for p in film.work.rglob("*") if p.is_file())
                    if film.work.exists() else None)
        seen.append(len(ledger_lines()))
        return real(*a, **k)

    monkeypatch.setattr(pipeline, "estimate_cost", watch)
    film.run()
    assert seen[0] == [f"running/{ledger.entries(film='topic')[0]['run']}.json"] and seen[1] == 0
    assert seen[2:] == seen[:2]


def test_an_estimate_that_raises_is_a_line_and_the_run_goes_on(film, monkeypatch):
    """Row 7. Mutation: the exception re-raised. Only the class is printed: a key in the message never is."""
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-ant-offline-secret-123")
    monkeypatch.setattr(pipeline, "estimate_cost", raising(RuntimeError("bad price table sk-ant-offline-secret-123")))
    film.run()
    text = film.report()
    assert field(sections(text)["header"], "Outcome") == "finished"
    assert estimate_line(sections(text)["Costs"]) == "Estimate at start: unavailable (RuntimeError)."
    assert "secret" not in text and "bad price table" not in text
    assert len(rows(sections(text)["Scenes"])) == 3 and (film.work / "test-film.mp4").exists()


def test_an_estimate_that_cannot_be_added_up_is_unavailable_too(film, monkeypatch):
    monkeypatch.setattr(pipeline, "estimate_cost", lambda *a, **k: {"claude": "free"})
    film.run()
    assert estimate_line(film.sec()["Costs"]) == "Estimate at start: unavailable (ValueError)."


@pytest.mark.parametrize("error", [KeyboardInterrupt(), SystemExit(3)], ids=["Ctrl-C", "SystemExit"])
def test_a_stop_during_the_estimate_is_a_stop_before_the_script_stage_and_says_it_was_not_made(film, monkeypatch, error):
    """E8: only Exception is caught; Ctrl-C and SystemExit go through, and the report says what is true."""
    monkeypatch.setattr(pipeline, "estimate_cost", raising(error))
    with pytest.raises(type(error)):
        film.run()
    sec = film.sec()
    assert field(sec["header"], "Outcome").startswith(f"stopped at setup: {type(error).__name__}")
    assert estimate_line(sec["Costs"]) == "Estimate at start: not made (stopped)."
    assert sec["Audio"].strip().startswith("Not reached") and film.work.joinpath("run_report.md").exists()


@pytest.mark.parametrize("ledger_eur, shown", [
    (0.998, "(+0% of the estimate)"),   # −0.2%: rounds to nothing, so no minus sign
    (1.002, "(+0% of the estimate)"),
    (0.994, "(−1% of the estimate)"),   # −0.6%: the minus stays
    (1.006, "(+1% of the estimate)"),
    (0.0, "(−100% of the estimate)"),
])
def test_a_percentage_that_rounds_to_zero_is_never_minus_zero(ledger_eur, shown, tmp_path):
    """W1: through the report's own line, from a canned estimate and ledger rows. Mutation: the sign taken from the
    unrounded number (`-0%`), and one that drops every minus sign."""
    run = run_report.Run(tmp_path, "r", "t", None, None, True)
    run.estimate = run_report.Estimate({"claude": 1.0}, {"claude": 2.0})
    line = run._estimate_lines([{"provider": "anthropic", "est_cost_eur": ledger_eur}])[0]
    assert line.endswith(f"{shown}.") and "−0%" not in line and "-0%" not in line


def test_the_accepted_attempt_is_its_position_in_the_log_not_the_last_attempt(tmp_path, monkeypatch):
    """W2: a hand-written log of three attempts, the second accepted. Mutation: the last attempt's position."""
    monkeypatch.setattr(config, "STILL_REVIEW_RETRIES", 2)
    log = {"accepted": "b.png", "done": True,
           "attempts": [{"still": "a.png", "ok": False, "problems": ["x"]}, {"still": "b.png", "ok": True, "problems": []},
                        {"still": "c.png", "ok": False, "problems": ["y"]}]}
    save_json(tmp_path / "review_x.json", log)
    run = run_report.Run(tmp_path, "r", "t", None, None, True)
    row = run_report.SceneRow(1, "c1", "still", "still", review="review_x.json")
    run._read_review(row)
    assert row.log is not None and row.log_error is None
    assert run._still_note(row) == "still: accepted on attempt 2 of 3"


@pytest.fixture
def sigint_raises():
    """Python's own SIGINT handler (a process started in the background inherits SIGINT ignored)."""
    old = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, old)


def test_a_real_ctrl_c_inside_the_estimates_probe_stops_the_run_cleanly_and_the_rerun_finishes(film, monkeypatch, sigint_raises):
    """A real SIGINT at the one blocking call the estimate adds (ffprobe of a cached narration, for a Manim scene): the
    report says the estimate was not made, the marker is gone, nothing is half written, and the rerun is a normal run."""
    film.run()  # the narrations are cached now, so the estimate probes them
    real = pipeline.duration
    monkeypatch.setattr(pipeline, "duration", lambda path: signal.raise_signal(signal.SIGINT))
    with pytest.raises(KeyboardInterrupt):
        film.run()
    sec = film.sec()
    assert field(sec["header"], "Outcome") == "stopped at setup: KeyboardInterrupt"
    assert estimate_line(sec["Costs"]) == "Estimate at start: not made (stopped)."
    assert not list((film.work / config.RUNNING_DIR).glob("*.json")), "the run's marker is removed with its report"
    assert not list(film.work.glob("run_report*.partial*"))
    monkeypatch.setattr(pipeline, "duration", real)
    film.run()
    assert field(film.sec()["header"], "Outcome") == "finished"
    assert re.match(r"Estimate at start: €", estimate_line(film.sec()["Costs"]))


def test_another_process_writing_the_same_ledger_while_the_run_goes_is_not_this_runs_spend(film, monkeypatch):
    """A second process (another run of this film, and another film) appends to the shared ledger while this run
    estimates, buys and reports: the line and the table count only this run's own entries."""
    stop = threading.Event()
    foreign = [{"film": "topic", "run": "another-run", "provider": "anthropic", "est_cost_eur": 0.002},
               {"film": "another-film", "run": "x", "provider": "google", "est_cost_eur": 0.003}]

    def other_process():
        while not stop.is_set():
            with ledger.ledger_path().open("a") as f:  # whole lines, as ledger.record writes them
                for e in foreign:
                    f.write(json.dumps({"time": "2026-12-16T09:00:00+00:00", "model": "m", "units": {"images": 1}, **e}) + "\n")
            time.sleep(0.001)

    ledger.ledger_path().parent.mkdir(parents=True, exist_ok=True)
    real = pipeline.estimate_cost
    thread = threading.Thread(target=other_process)
    monkeypatch.setattr(pipeline, "estimate_cost", lambda *a, **k: (thread.start() if not thread.is_alive() else None, real(*a, **k))[1])
    try:
        film.run()
    finally:
        stop.set()
        thread.join()
    mine = [e for e in ledger_lines() if e.get("run") not in (None, "another-run", "x")]
    spent = sum(e["est_cost_eur"] for e in mine)
    assert 0 < spent < 1.0 and len(ledger_lines()) > len(mine)
    assert f"this run's ledger: €{spent:.3f}" in estimate_line(film.sec()["Costs"])
    assert field(film.sec()["header"], "Outcome") == "finished"


def test_a_run_refused_for_its_brief_still_has_its_estimate_line(film, monkeypatch, tmp_path):
    """E8: the refusal (D25's guard) comes after the estimate, which is made as for any run."""
    monkeypatch.setattr(pipeline, "get_script", REAL_GET_SCRIPT)
    film.work.mkdir(parents=True)
    (film.work / "outline.json").write_text("{}")  # a script written without a brief...
    brief = tmp_path / "brief.md"
    brief.write_text("# Facts\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="without a brief; this run has one"):
        film.run("--brief", str(brief))  # ...and this run has one
    sec = film.sec()
    # the outline there is hand-made junk, so the estimate itself cannot be made: it says so, and the run's own
    # refusal is still the outcome (D26)
    assert estimate_line(sec["Costs"]) == "Estimate at start: unavailable (KeyError)."
    assert field(sec["header"], "Outcome").startswith("stopped at script: RuntimeError: The script in ")

    film.work.joinpath("outline.json").unlink()
    (film.work / "outline.json").write_text(json.dumps({"chapters": []}))
    with pytest.raises(RuntimeError, match="without a brief; this run has one"):
        film.run("--brief", str(brief))
    assert re.match(r"Estimate at start: €\d+\.\d{3} \(worst €\d+\.\d{3}\); this run's ledger: €0\.000",
                    estimate_line(film.sec()["Costs"]))


def test_a_rerun_that_buys_nothing_has_a_ledger_of_zero_and_no_percentage_of_a_zero_estimate(film, monkeypatch):
    film.run()
    monkeypatch.setattr(pipeline, "estimate_cost", lambda *a, **k: {"claude": 0.0, "elevenlabs": 0.0, "images": 0.0,
                                                                     "veo": 0.0, "thumbnail": 0.0})
    film.run()
    assert estimate_line(film.sec()["Costs"]) == (
        "Estimate at start: €0.000 (worst €0.000); this run's ledger: €0.000.")


def test_a_cached_rerun_is_estimated_at_what_estimate_says_and_the_ledger_is_zero(film):
    film.run()
    typical = sum(pipeline.estimate_cost(config.DEFAULT_MINUTES, film.work, True, False).values())
    film.run()
    line = estimate_line(film.sec()["Costs"])
    assert f"Estimate at start: €{typical:.3f} " in line and "this run's ledger: €0.000" in line


def test_providers_whose_ledger_differs_from_the_estimate_by_more_than_five_cents_are_listed(film, monkeypatch):
    """E9: claude -> anthropic, images + veo + thumbnail -> google, elevenlabs -> elevenlabs."""
    monkeypatch.setattr(pipeline, "estimate_cost", lambda *a, **k: {"claude": 1.0, "elevenlabs": 0.0, "images": 0.4,
                                                                     "veo": 0.4, "thumbnail": 0.2})
    film.run()
    costs = film.sec()["Costs"]
    table = {r[0]: r[1:] for r in rows(costs.split("this run's ledger:", 1)[1].split("\n\n", 1)[1])}
    assert set(table) == {"anthropic", "google"}, "elevenlabs agrees with its estimate within five cents"
    assert table["anthropic"][0] == "€1.000" and table["google"][0] == "€1.000"
    made = ledger_lines()
    assert euros_of(table["anthropic"][1]) == pytest.approx(sum(e["est_cost_eur"] for e in made if e["provider"] == "anthropic"), abs=5e-4)
    assert euros_of(table["google"][1]) == pytest.approx(sum(e["est_cost_eur"] for e in made if e["provider"] == "google"), abs=5e-4)


def euros_of(cell: str) -> float:
    return float(cell.removeprefix("€"))


def test_a_provider_is_listed_only_when_it_differs_by_more_than_five_cents(film, monkeypatch):
    """A rerun buys nothing, so its ledger is 0: an estimate of €0.05 for a provider is not listed, €0.0501 is."""
    film.run()

    def estimate_of(claude):
        monkeypatch.setattr(pipeline, "estimate_cost", lambda *a, **k: {"claude": claude, "elevenlabs": 0.0, "images": 0.0,
                                                                         "veo": 0.0, "thumbnail": 0.0})
        film.run()
        return film.sec()["Costs"]

    assert "| Provider | Estimated |" not in estimate_of(0.05)
    assert [r[0] for r in rows(estimate_of(0.0501).split("of the estimate).")[1].strip())] == ["anthropic"]


def test_a_report_with_no_estimate_made_says_so(tmp_path):
    work = tmp_path / "build" / "a-film"
    with run_report.recording(work, "A film", None, None, allow_veo=True):
        pass
    assert estimate_line(sections((work / "run_report.md").read_text(encoding="utf-8"))["Costs"]) == (
        "Estimate at start: not made.")


def test_the_estimate_flag_alone_still_writes_nothing_and_makes_no_report(film, capsys):
    film.run("--estimate")
    assert "Projected cost" in capsys.readouterr().out
    assert not film.work.exists() and ledger_lines() == []


def test_a_hundred_cached_scenes_are_estimated_in_a_few_seconds(film, monkeypatch):
    """E10: the estimate runs on every real run, twice. On a fully cached 100-scene build it makes no paid call and
    reads only what is on disk (one ffprobe per cached Manim scene and estimate)."""
    kinds = ["ai_video", "still", "still", "manim"]
    film.script["scenes"] = [a_scene(i, kinds[i % 4], f"picture {i}") | {"narration": f"Line number {i} of the film."}
                             for i in range(1, 101)]
    film.run()
    probes = []
    real = pipeline.duration
    monkeypatch.setattr(pipeline, "duration", lambda path: probes.append(path) or real(path))
    t0 = time.perf_counter()
    film.run("--estimate")
    both = time.perf_counter() - t0
    assert both < 10.0, f"two estimates of 100 cached scenes took {both:.1f} s"
    assert len(probes) <= 2 * 100, "at most one duration probe per scene and estimate"
    print(f"\nestimate wall time on 100 cached scenes (typical and worst): {both:.2f} s, {len(probes)} probes")


# --- 3. QA margins --------------------------------------------------------------------------------------------------

def base_passes(kind: str, a: float, b: float = 0.0) -> bool:
    """The pass/fail of each margin check exactly as the base computed it (before P3-8)."""
    if kind == "duration":
        return abs(a - 1) <= config.QA_DURATION_TOL
    if kind == "loudness":
        return abs(a - config.TARGET_LUFS) <= config.QA_LOUDNESS_TOL_LU
    if kind == "true_peak":
        return a <= config.QA_MAX_TRUE_PEAK_DBTP
    return a >= config.QA_MIN_DUCKING_DB


def duration_check(monkeypatch, ratio):
    script = {"scenes": [{"narration": "word " * 60}]}
    words = 60
    expected = (words / config.WORDS_PER_MIN * 60 + (config.LEAD_IN_S + config.TAIL_S)
                + (config.FINAL_TAIL_S - config.TAIL_S))
    monkeypatch.setattr(qa, "video_duration", lambda p: expected * ratio)
    return qa.check_duration(Path("x.mp4"), script)


GRID = {
    "duration": [0.5, 0.7, 0.85, 1.0, 1.29, 1.3, 1.3000001, 1.31, 1.6],
    "loudness": [-18.0, -17.01, -17.0, -16.99, -16.0, -15.0, -14.99, -14.0],
    "true_peak": [-30.0, -1.01, -1.0, -0.99, 0.0, 2.0],
    "ducking": [0.0, 5.99, 6.0, 6.01, 8.4, 12.0],
}


def a_check(kind: str, x: float, monkeypatch) -> dict:
    if kind == "duration":
        return duration_check(monkeypatch, x)
    if kind in ("loudness", "true_peak"):
        monkeypatch.setattr(qa, "loudness", lambda p: (x, -10.0) if kind == "loudness" else (-16.0, x))
        loud, peak = qa.check_loudness(Path("x.mp4"))
        return loud if kind == "loudness" else peak
    raise AssertionError(kind)


@pytest.mark.parametrize("kind", ["duration", "loudness", "true_peak"])
def test_the_margin_is_room_inside_the_limit_and_the_verdict_is_the_one_the_base_gave(kind, monkeypatch):
    """Positive inside, negative outside, and `passed` is what the base said for every value (boundaries included).
    Mutation: the sign flipped."""
    for x in GRID[kind]:
        c = a_check(kind, x, monkeypatch)
        assert c["passed"] is base_passes(kind, x), (kind, x)
        if c["passed"]:
            assert math.copysign(1.0, c["margin"]) > 0, (kind, x, c)
        else:  # outside: negative, and even a shortfall that rounds to nothing keeps its sign (-0.0)
            assert math.copysign(1.0, c["margin"]) < 0, (kind, x, c)
        assert c["limit"] == {"duration": 30.0, "loudness": 1.0, "true_peak": -1.0}[kind]


def test_each_margin_is_in_its_checks_own_unit(monkeypatch):
    assert a_check("duration", 1.1, monkeypatch)["margin"] == pytest.approx(20.0, abs=0.01)  # % of the estimate
    assert a_check("loudness", -16.4, monkeypatch)["margin"] == 0.6                           # LU
    assert a_check("true_peak", -1.9, monkeypatch)["margin"] == 0.9                          # dB under the ceiling
    c = a_check("duration", 1.4, monkeypatch)
    assert c["margin"] == pytest.approx(-10.0, abs=0.01) and not c["passed"]


def test_ducking_margin_uses_the_unrounded_depth(monkeypatch, tmp_path):
    """depth 6.04 is shown as 6.0 and passes with a margin of 0.04, not 0.0 (E5)."""
    work = tmp_path
    (work / "narrated.mp4").write_bytes(b"n")
    (work / "music_bed.wav").write_bytes(b"b")
    final = work / "film.mp4"
    final.write_bytes(b"f")
    monkeypatch.setattr(qa, "is_fresh", lambda *a: True)
    monkeypatch.setattr(qa, "mix_key", lambda *a: "k")
    monkeypatch.setattr(qa, "video_duration", lambda p: 60.0)
    monkeypatch.setattr(config, "MUSIC_FADE_S", 0.1)
    # a voice with long speech and long pauses; the music reads 0 dB before and after the master, and the film
    # (read last) sits 6.04 dB lower while the voice speaks than in the pauses
    voice = ([-20.0] * 40 + [-70.0] * 40) * 3
    heard = [-30.0 if v > -40 else -30.0 + 6.04 for v in voice]
    answers = iter([voice, [0.0] * len(voice), [0.0] * len(voice), heard])  # narrated, premaster, music, final
    monkeypatch.setattr(qa, "levels_db", lambda inputs, graph=None: next(answers))
    c = qa.check_ducking(final)
    assert c["value"] == 6.0 and c["passed"] and c["margin"] == 0.04 and c["limit"] == config.QA_MIN_DUCKING_DB


def test_checks_that_measure_nothing_have_no_margin(monkeypatch, tmp_path):
    """Pass/fail checks carry neither limit nor margin; ducking not measured has no margin either."""
    assert "margin" not in qa.check(True, 3, "3 scenes") and "limit" not in qa.check(True, 3, "3 scenes")
    final = tmp_path / "film.mp4"
    final.write_bytes(b"f")
    skipped = qa.check_ducking(final)  # no music bed
    assert skipped["passed"] and skipped["value"] is None and "margin" not in skipped
    (tmp_path / "music_bed.wav").write_bytes(b"b")
    monkeypatch.setattr(qa, "is_fresh", lambda *a: False)
    monkeypatch.setattr(qa, "mix_key", lambda *a: "k")
    stale = qa.check_ducking(final)
    assert not stale["passed"] and stale["value"] is None and "margin" not in stale


def test_a_silent_films_true_peak_has_no_margin_and_qa_json_is_valid_json(monkeypatch, tmp_path):
    """E5/E10: -inf dBTP is a pass with no room that can be written down: the margin is None (absent), and qa.json
    holds no Infinity."""
    monkeypatch.setattr(qa, "loudness", lambda p: (-70.0, -math.inf))
    loud, peak = qa.check_loudness(tmp_path / "film.mp4")
    assert peak["passed"] is True and "margin" not in peak
    assert loud["passed"] is False and loud["margin"] < 0

    (tmp_path / "script.json").write_text(json.dumps({"scenes": [{"narration": "a b c"}]}))
    (tmp_path / "manifest.json").write_text(json.dumps({"scenes": [{"clip": "c.mp4"}]}))
    final = tmp_path / "film.mp4"
    monkeypatch.setattr(qa, "video_duration", lambda p: 5.0)
    monkeypatch.setattr(qa, "check_ducking", lambda f: qa.check(True, None, "≥ 6.0 dB", "skipped: no music bed"))
    monkeypatch.setattr(qa, "check_black", lambda f: qa.check(True, [], "no black"))
    monkeypatch.setattr(qa, "check_crossfades", lambda w: qa.check(True, [], "silent"))
    report = qa.run_qa(final)
    assert report["checks"]["true_peak"]["value"] == -math.inf, "the report handed back is what was measured"

    def strict(constant):
        raise AssertionError(f"qa.json holds {constant}")

    written = json.loads((tmp_path / "qa.json").read_text(), parse_constant=strict)
    assert written["checks"]["true_peak"]["value"] is None and "margin" not in written["checks"]["true_peak"]
    assert written["checks"]["loudness"]["margin"] == report["checks"]["loudness"]["margin"]


def test_a_nan_loudness_has_no_margin_and_qa_json_is_still_strict_json(monkeypatch, tmp_path):
    """S2: NaN is not a number either: a failed check, no `margin` key, a null value in qa.json (no `NaN`)."""
    monkeypatch.setattr(qa, "loudness", lambda p: (math.nan, -3.0))
    (tmp_path / "script.json").write_text(json.dumps({"scenes": [{"narration": "a b c"}]}))
    (tmp_path / "manifest.json").write_text(json.dumps({"scenes": [{"clip": "c.mp4"}]}))
    monkeypatch.setattr(qa, "video_duration", lambda p: 5.0)
    monkeypatch.setattr(qa, "check_ducking", lambda f: qa.check(True, None, "≥ 6.0 dB", "skipped: no music bed"))
    monkeypatch.setattr(qa, "check_black", lambda f: qa.check(True, [], "no black"))
    monkeypatch.setattr(qa, "check_crossfades", lambda w: qa.check(True, [], "silent"))
    report = qa.run_qa(tmp_path / "film.mp4")
    assert report["checks"]["loudness"]["passed"] is False and "margin" not in report["checks"]["loudness"]

    def strict(constant):
        raise AssertionError(f"qa.json holds {constant}")

    written = json.loads((tmp_path / "qa.json").read_text(), parse_constant=strict)
    assert written["checks"]["loudness"]["value"] is None and "margin" not in written["checks"]["loudness"]
    assert written["checks"]["true_peak"]["margin"] == 2.0 and written["passed"] is False


# --- 3. the report's QA table: the Margin column and the closest check ----------------------------------------------

def qa_with(film, **checks):
    film.qa["checks"] = checks
    film.qa["passed"] = all(c["passed"] for c in checks.values())


def margin_of(film, name):
    return next(r for r in rows(film.sec()["QA"]) if r[0] == name)[4]


def test_the_margin_column_shows_sign_value_and_unit_and_a_dash_where_there_is_none(film):
    qa_with(film,
            duration=qa.check(True, 31.2, "t", limit=30.0, margin=12.4),
            scene_count=qa.check(True, 5, "5 scenes"),
            loudness=qa.check(True, -15.2, "t", limit=1.0, margin=0.2),
            true_peak=qa.check(True, -3.0, "t", limit=-1.0, margin=2.0),
            ducking=qa.check(True, None, "t", "skipped: no music bed"))
    film.run()
    table = rows(film.sec()["QA"])
    assert [r[4] for r in table] == ["+12.40 %", "—", "+0.20 LU", "+2.00 dB", "—"]
    assert lines_of(film.sec()["QA"])[1] == "| Check | Result | Value | Target | Margin | Detail |"


def test_a_failed_check_never_shows_a_plus_and_a_passed_one_never_a_minus(film):
    """E5: the sign follows `passed`, never the rounding of the margin."""
    qa_with(film,
            loudness=qa.check(False, -14.999, "t", limit=1.0, margin=-0.0),      # failed by less than rounding shows
            true_peak=qa.check(False, -0.5, "t", limit=-1.0, margin=0.01),        # inconsistent input: still a failure
            ducking=qa.check(True, 6.0, "t", limit=6.0, margin=0.0),             # on the line, inside it
            duration=qa.check(True, 30.0, "t", limit=30.0, margin=-0.0))
    with pytest.raises(SystemExit):
        film.run()
    shown = {r[0]: r[4] for r in rows(film.sec()["QA"])}
    assert shown == {"loudness": "−0.00 LU", "true_peak": "−0.01 dB", "ducking": "+0.00 dB", "duration": "+0.00 %"}


def test_a_margin_that_is_not_a_finite_number_is_a_dash(film):
    qa_with(film, loudness=qa.check(True, -16.0, "t", limit=1.0, margin=1.0) | {"margin": float("inf")},
            true_peak=qa.check(True, -math.inf, "t") | {"margin": "lots"})
    film.run()
    assert [r[4] for r in rows(film.sec()["QA"])] == ["—", "—"]
    assert "Closest to its limit" not in film.sec()["QA"]


def closest(film) -> str:
    return next(line for line in film.sec()["QA"].splitlines() if line.startswith("Closest to its limit"))


def test_the_closest_check_is_the_one_with_the_least_room_for_its_own_limit(film):
    """Ranked by margin over the check's scale: 10 % of 30 %, 0.4 of 1 LU, 0.5 dB of 1 dB, 1.0 dB of 6 dB."""
    qa_with(film,
            duration=qa.check(True, 31.2, "t", limit=30.0, margin=10.0),
            loudness=qa.check(True, -15.6, "t", limit=1.0, margin=0.4),
            true_peak=qa.check(True, -1.5, "t", limit=-1.0, margin=0.5),
            ducking=qa.check(True, 7.0, "t", limit=6.0, margin=1.0))
    film.run()
    assert closest(film) == "Closest to its limit: ducking (+1.00 dB)."


def test_a_true_peak_is_judged_on_a_one_db_scale(film):
    """QA_MAX_TRUE_PEAK_DBTP is a ceiling, not a width: half a dB under it is 0.5 of the yardstick (E6)."""
    qa_with(film,
            loudness=qa.check(True, -15.6, "t", limit=1.0, margin=0.4),
            true_peak=qa.check(True, -1.5, "t", limit=-1.0, margin=0.5))
    film.run()
    assert closest(film) == "Closest to its limit: loudness (+0.40 LU)."  # 0.4 < 0.5; on a 6 dB scale the peak would win

    qa_with(film,
            loudness=qa.check(True, -15.6, "t", limit=1.0, margin=0.4),
            true_peak=qa.check(True, -1.3, "t", limit=-1.0, margin=0.3))
    film.run()
    assert closest(film) == "Closest to its limit: true_peak (+0.30 dB)."


def test_a_failed_check_is_named_first_even_beside_a_passed_one_with_less_room(film):
    qa_with(film,
            loudness=qa.check(True, -16.0, "t", limit=1.0, margin=0.01),
            ducking=qa.check(False, 5.0, "t", limit=6.0, margin=-1.0),
            true_peak=qa.check(False, -0.2, "t", limit=-1.0, margin=-0.8))
    with pytest.raises(SystemExit):
        film.run()
    # ranked by margin over scale: ducking -1.0 / 6 dB = -0.17, true_peak -0.8 / 1 dB = -0.8: the worse one first
    assert closest(film) == "Closest to its limit: true_peak (−0.80 dB)."


def test_a_failed_check_without_a_margin_is_named_too(film):
    qa_with(film,
            loudness=qa.check(True, -16.0, "t", limit=1.0, margin=0.5),
            ducking=qa.check(False, None, "t", "no speech long enough"))
    with pytest.raises(SystemExit):
        film.run()
    assert closest(film) == "Closest to its limit: ducking (failed, no margin)."


def test_a_pass_fail_check_that_fails_is_named_when_nothing_else_has_a_margin(film):
    qa_with(film, black_frames=qa.check(False, [(1.0, 2.0)], "no black"))
    with pytest.raises(SystemExit):
        film.run()
    assert closest(film) == "Closest to its limit: black_frames (failed, no margin)."


def test_checks_without_any_margin_have_no_closest_line(film):
    qa_with(film, scene_count=qa.check(True, 3, "3 scenes"))
    film.run()
    assert "Closest" not in film.sec()["QA"]


# --- pins -----------------------------------------------------------------------------------------------------------

def test_no_clip_name_and_no_level_file_name_depends_on_who_is_listening(tmp_path, monkeypatch):
    """D9: the observer and the scene id are no part of any key. The same builds with and without them name every
    clip and level file the same (test_master_level pins those names against the base's)."""
    monkeypatch.setattr(assembly, "run", fake_ffmpeg)
    monkeypatch.setattr(assembly, "duration", lambda p: 3.0)
    monkeypatch.setattr(assembly, "W", config.WIDTH)
    monkeypatch.setattr(assembly, "H", config.HEIGHT)

    def build(folder: Path, listening: bool) -> tuple[set[str], set[str]]:
        monkeypatch.setattr(assembly, "level_observer", (lambda *a: None) if listening else None)
        for i, kind in enumerate(["still", "manim"]):
            visual, narr = tmp_path / f"v{i}.bin", tmp_path / f"n{i}.bin"
            visual.write_bytes(f"picture {i}".encode())
            narr.write_bytes(f"narration {i}".encode())
            assembly.build_scene_clip(visual, narr, folder, kind, i + 1)
        return ({p.name for p in folder.glob("*.mp4")}, {p.name for p in folder.glob("level_*.json")})

    assert build(tmp_path / "heard", True) == build(tmp_path / "unheard", False)
    assert len(build(tmp_path / "again", True)[0]) == 2


def test_paid_files_are_named_by_the_same_functions_as_before(film):
    """D9: an audio file, a still, its review log and a Manim render are where their cache_path functions say, and the
    run (with its estimate) made nothing else of the kind: nothing is re-keyed."""
    film.run()
    scenes = film.script["scenes"]
    visuals = film.work / "visuals"
    expected = {voice.cache_path(s["narration"], film.work / "audio") for s in scenes}
    assert {p for p in (film.work / "audio").glob("*.mp3")} == expected
    stills = {image_agent.cache_path(scenes[0], visuals), image_agent.cache_path(scenes[1], visuals)}
    assert stills <= set(visuals.glob("still_*.png"))
    assert {image_agent.review_path(s, visuals) for s in scenes[:2]} == set(visuals.glob("review_*.json"))
