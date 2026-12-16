"""P3-9: the build remembers whether Veo is allowed (`build/<slug>/ai_video`, D25's pattern).

A rerun that leaves out `--no-ai-video` must not buy Veo clips nobody asked for (about EUR 2.94 each, D20).
Every row of the state table (the record: none, on, off, malformed; the flag: none, --ai-video,
--no-ai-video; a run and an estimate) is a test below. Veo requests are counted at the provider's
`generate_videos`; providers are faked as in test_run_report.py. Only `off`, or `on` typed as
`--ai-video`, is ever recorded: a run that is on by default writes nothing (so the default can change
later and reach old builds)."""
import os
import re
import shutil
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from pilot_world import World

import config
import ledger
import pipeline
import qa
import run_report
from agents import ai_video, google_client, manim_agent, still_critic, voice
from scripts import make_pilot
from utils import load_json, save_json

REAL_GET_SCRIPT = pipeline.get_script  # the film fixture fakes it
OFF_MTIME_NS = 1_000_000_000_000_000_000  # long ago: a rewrite would show in the mtime


def touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"stand-in")
    return path


def a_scene(i, kind, description):
    return {"id": i, "chapter": 1, "concept": f"c{i}", "narration": f"Line number {i} is spoken here.",
            "visual_type": kind, "visual_description": description}


@pytest.fixture(name="film")
def film_fixture(monkeypatch, tmp_path, media):
    """pipeline.main() end to end on two Veo scenes and a still, assembly and QA stood in for. Counts every
    `generate_videos` (veos) and every image request (images)."""
    still = (media / "still.png").read_bytes()
    narration = (media / "n_short.mp3").read_bytes()
    script = {"title": "Test film", "scenes": [
        a_scene(1, "ai_video", "picture one"), a_scene(2, "ai_video", "picture two"),
        a_scene(3, "still", "picture three")]}
    state = SimpleNamespace(script=script, work=Path(config.BUILD_DIR) / "topic", veos=[], images=[], estimates=[])

    class Models:
        def generate_content(self, model, contents, config):
            state.images.append(contents)
            part = SimpleNamespace(inline_data=SimpleNamespace(data=still, mime_type="image/png"), thought=None)
            return SimpleNamespace(parts=[part])

        def generate_videos(self, model, source, config):
            state.veos.append(source.prompt)
            videos = [] if "refuses" in source.prompt else [SimpleNamespace(video=SimpleNamespace(
                save=lambda path: shutil.copy(media / "ai.mp4", path)))]
            return SimpleNamespace(done=True, error=None, response=SimpleNamespace(generated_videos=videos))

    def get_script(topic, minutes, work, skip_critic, brief=None):
        if (work / "script.json").exists():
            return load_json(work / "script.json")
        save_json(work / "script.json", state.script)
        return state.script

    real_estimate = pipeline.estimate_cost

    def spy(*args, **kwargs):
        state.estimates.append(real_estimate(*args, **kwargs))
        return state.estimates[-1]

    monkeypatch.setattr(config, "GOOGLE_API_KEY", "offline-test")
    monkeypatch.setattr(config, "BUDGET_EUR", 100.0)
    monkeypatch.setattr(config, "VEO_MAX_PER_DAY", 10)
    monkeypatch.setattr(config, "MUSIC_DIR", str(tmp_path / "no_music"))
    monkeypatch.setattr(google_client, "make", lambda: SimpleNamespace(
        models=Models(), files=SimpleNamespace(download=lambda file: None)))
    monkeypatch.setattr(voice.requests, "post", lambda url, headers, json, timeout: SimpleNamespace(
        status_code=200, content=narration, text="", headers={}))
    monkeypatch.setattr(still_critic, "review", lambda scene, still: {"ok": True, "problems": []})
    monkeypatch.setattr(manim_agent, "render_scene", lambda scene, target_s, out_dir, atmospheric: (
        out_dir.mkdir(parents=True, exist_ok=True), Path(shutil.copy(media / "manim.mp4", out_dir / f"manim_{scene['id']}.mp4")))[1])
    monkeypatch.setattr(pipeline, "get_script", get_script)
    monkeypatch.setattr(pipeline, "estimate_cost", spy)
    monkeypatch.setattr(pipeline.metadata, "write_metadata", lambda work: None)
    monkeypatch.setattr(pipeline.thumbnail, "make", lambda work, failures: None)
    monkeypatch.setattr(pipeline.qa, "print_report", lambda report: None)
    monkeypatch.setattr(qa, "run_qa", lambda path: {"passed": True, "checks": {}})
    monkeypatch.setattr(pipeline, "build_scene_clip",
                        lambda visual, narration, out_dir, kind, scene_id, *rest: touch(out_dir / f"clip_{scene_id}.mp4"))
    monkeypatch.setattr(pipeline, "crossfade_concat", lambda clips, out: touch(out))
    monkeypatch.setattr(pipeline, "video_duration", lambda path: 90.0)
    monkeypatch.setattr(pipeline.music, "placeholder_pad", lambda out: touch(out))
    monkeypatch.setattr(pipeline.music, "build_bed", lambda tracks, total, out, seed: touch(out))
    monkeypatch.setattr(pipeline, "add_music", lambda narrated, bed, out: touch(out))

    def run(*argv):
        monkeypatch.setattr(sys, "argv", ["pipeline.py", "topic", *argv])
        pipeline.main()

    def record():
        path = state.work / config.VEO_FILE
        return path.read_text(encoding="utf-8") if path.exists() else None

    def set_record(text, mtime_ns=OFF_MTIME_NS):
        state.work.mkdir(parents=True, exist_ok=True)
        path = state.work / config.VEO_FILE
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
        os.utime(path, ns=(mtime_ns, mtime_ns))
        return path

    def files():
        """Every file under the build, with its bytes and mtime, so 'nothing was written' is exact."""
        if not state.work.exists():
            return None
        return {str(p.relative_to(state.work)): (p.read_bytes(), p.stat().st_mtime_ns)
                for p in sorted(state.work.rglob("*")) if p.is_file()}

    def clear_veos():
        state.veos.clear()

    state.run, state.record, state.set_record, state.files = run, record, set_record, files
    state.report = lambda: (state.work / "run_report.md").read_text(encoding="utf-8")
    state.clear_veos = clear_veos
    return state


@pytest.fixture
def out(capsys):
    """The stdout printed since the last call, as lines."""
    return lambda: capsys.readouterr().out.splitlines()


def stat_of(path: Path):
    return path.read_bytes(), path.stat().st_mtime_ns


# --- the state table: every record x every flag, for a run and for an estimate -------------------

ON, OFF = "on\n", "off\n"
F_NONE, F_AI, F_NO = (), ("--ai-video",), ("--no-ai-video",)
SWITCH_ON = "• ai video: this build is recorded as off; this run turns it on (--ai-video)"
SWITCH_OFF = "• ai video: this build is recorded as on; this run turns it off (--no-ai-video)"
# (record, flag, Veo requests, record after, the line, the switch line)
ROWS = [
    (None, F_NONE, 2, None, "• ai video: on (default)", None),
    (None, F_AI, 2, ON, "• ai video: on (--ai-video)", None),
    (None, F_NO, 0, OFF, "• ai video: off (--no-ai-video)", None),
    (ON, F_NONE, 2, ON, "• ai video: on (recorded in the build)", None),
    (ON, F_AI, 2, ON, "• ai video: on (--ai-video)", None),
    (ON, F_NO, 0, OFF, "• ai video: off (--no-ai-video)", SWITCH_OFF),
    (OFF, F_NONE, 0, OFF, "• ai video: off (recorded in the build)", None),
    (OFF, F_AI, 2, ON, "• ai video: on (--ai-video)", SWITCH_ON),
    (OFF, F_NO, 0, OFF, "• ai video: off (--no-ai-video)", None),
]


def row_id(row):
    record, flag, *_ = row
    return f"record-{(record or 'none').strip()}-{(flag or ('no-flag',))[0].lstrip('-')}"


@pytest.mark.parametrize("row", ROWS, ids=row_id)
def test_a_run_follows_the_flag_then_the_record_then_the_default_and_records_only_what_it_must(film, out, row):
    record, flag, veos, after, line, switch = row
    if record is not None:
        path = film.set_record(record)
        before = stat_of(path)

    film.run(*flag)

    printed = out()
    assert len(film.veos) == veos
    assert film.record() == after
    assert line in printed
    assert [p for p in printed if "this build is recorded" in p] == ([switch] if switch else [])
    if record is not None and record == after:
        assert stat_of(film.work / config.VEO_FILE) == before, "an unchanged record is never rewritten"
    if veos == 0:
        assert not list((film.work / "visuals").glob("ai_*.mp4")), "no Veo clip was made"
        assert len(film.images) == 3, "the ai_video scenes got stills instead"
    else:
        assert len(film.images) == 1, "only the still scene needed the image model"


@pytest.mark.parametrize("row", ROWS, ids=row_id)
def test_an_estimate_reads_the_record_and_the_flags_the_same_way_and_writes_nothing(film, out, row):
    record, flag, veos, after, line, switch = row
    if record is not None:
        film.set_record(record)
    before = film.files()

    film.run("--estimate", *flag)

    printed = out()
    assert film.files() == before, "an estimate writes nothing (not even a build folder)"
    if record is None:
        assert not film.work.exists()
    assert film.veos == [] and film.images == []
    assert line in printed
    expected = switch.replace("this run turns", "this run would turn") if switch else None
    assert [p for p in printed if "this build is recorded" in p] == ([expected] if expected else [])
    assert (film.estimates[0]["veo"] > 0) == bool(veos), "Veo is priced exactly when the choice is on"
    assert (film.estimates[0]["veo"] == 0) == (not veos)


@pytest.mark.parametrize("flag", [F_NONE, F_AI, F_NO], ids=["no-flag", "ai-video", "no-ai-video"])
@pytest.mark.parametrize("estimate", [False, True], ids=["run", "estimate"])
@pytest.mark.parametrize("bad", [b"maybe\n", b"", b"ON\n", b"on off\n", b"\xff\xfe\x00"], ids=lambda b: repr(b))
def test_a_malformed_record_is_a_usage_error_naming_the_file_and_nothing_is_written(film, capsys, bad, estimate, flag):
    path = film.set_record(bad)
    before = film.files()

    with pytest.raises(SystemExit) as stop:
        film.run(*(["--estimate"] if estimate else []), *flag)

    assert stop.value.code == 2
    err = capsys.readouterr().err
    assert str(path) in err and "delete it, then write `off` (or `on`)" in err and "on by default" in err
    assert film.files() == before and film.veos == [] and film.images == []
    assert not list((film.work / "running").glob("*")) if (film.work / "running").exists() else True


@pytest.mark.parametrize("estimate", [False, True], ids=["run", "estimate"])
def test_a_record_that_is_a_folder_is_a_usage_error_too_not_a_traceback(film, capsys, estimate):
    (film.work / config.VEO_FILE).mkdir(parents=True)

    with pytest.raises(SystemExit) as stop:
        film.run(*(["--estimate"] if estimate else []))

    assert stop.value.code == 2 and "delete it, then write `off` (or `on`)" in capsys.readouterr().err
    assert film.veos == []


@pytest.mark.parametrize("estimate", [False, True], ids=["run", "estimate"])
def test_both_flags_together_are_a_usage_error_and_create_nothing(film, capsys, estimate):
    with pytest.raises(SystemExit) as stop:
        film.run("--ai-video", "--no-ai-video", *(["--estimate"] if estimate else []))

    assert stop.value.code == 2 and "not allowed with argument" in capsys.readouterr().err
    assert not film.work.exists() and film.veos == []


def test_the_help_says_what_each_flag_does(capsys, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["pipeline.py", "--help"])
    with pytest.raises(SystemExit):
        pipeline.main()
    text = " ".join(capsys.readouterr().out.split())
    assert "--no-ai-video" in text and "the build remembers it" in text
    assert "--ai-video" in text and "(it costs money)" in text and "recorded --no-ai-video" in text


# --- the acceptance scenarios, as sequences of runs -----------------------------------------------

def test_a_rerun_after_no_ai_video_requests_no_veo_says_so_and_its_estimate_prices_none(film, out):
    film.run("--no-ai-video")
    assert film.record() == OFF and film.veos == []
    out()

    film.run()

    printed = out()
    assert film.veos == [] and "• ai video: off (recorded in the build)" in printed
    film.run("--estimate")
    assert film.estimates[-1]["veo"] == 0
    assert film.record() == OFF


def test_ai_video_on_that_build_requests_veo_for_the_ai_video_scenes_says_the_switch_and_records_on(film, out):
    film.run("--no-ai-video")
    out()

    film.run("--ai-video")

    printed = out()
    assert sorted(film.veos) == [f"picture {w}" + config.STYLES["calm"]["ai_video"] for w in ("one", "two")]
    assert SWITCH_ON in printed and "• ai video: on (--ai-video)" in printed
    assert film.record() == ON


def test_a_fresh_build_with_no_flag_and_a_key_buys_veo_as_before_and_records_nothing(film):
    film.run()

    assert len(film.veos) == 2
    assert film.record() is None and not (film.work / config.VEO_FILE).exists()


def test_a_later_rerun_of_a_default_on_build_is_still_on_by_default_not_recorded(film, out):
    film.run()
    out()

    film.run()

    assert "• ai video: on (default)" in out() and film.record() is None


def test_an_estimate_on_a_fresh_build_with_no_ai_video_writes_nothing_and_makes_no_folder(film):
    film.run("--estimate", "--no-ai-video")

    assert not film.work.exists()
    assert film.estimates[0]["veo"] == 0 and film.veos == []


def test_no_flag_ai_video_or_no_ai_video_alone_on_a_build_with_no_key_is_still_recorded_as_chosen(film, out, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_API_KEY", "")

    film.run("--ai-video")

    printed = out()
    assert film.record() == ON and film.veos == []
    assert "• ai video: on (--ai-video); no GOOGLE_API_KEY, so Veo and still scenes use Manim" in printed
    assert film.images == [], "no key: not a still either"


def test_with_no_key_and_nothing_else_said_the_line_says_manim_and_nothing_is_recorded(film, out, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_API_KEY", "")

    film.run()

    assert "• ai video: on (default); no GOOGLE_API_KEY, so Veo and still scenes use Manim" in out()
    assert film.record() is None


def test_with_no_key_and_off_the_line_does_not_blame_the_missing_key(film, out, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_API_KEY", "")

    film.run("--no-ai-video")

    printed = out()
    assert "• ai video: off (--no-ai-video)" in printed and not [p for p in printed if "GOOGLE_API_KEY" in p]
    assert film.record() == OFF, "the choice is recorded, never whether a key exists"


def test_a_key_that_appears_later_does_not_override_a_recorded_off(film, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_API_KEY", "")
    film.run("--no-ai-video")

    monkeypatch.setattr(config, "GOOGLE_API_KEY", "offline-test")
    film.run()

    assert film.veos == []


def test_a_run_refused_for_a_brief_conflict_writes_no_record(film, tmp_path, monkeypatch):
    brief = tmp_path / "brief.md"
    brief.write_text("# a brief\n", encoding="utf-8")
    film.work.mkdir(parents=True)
    (film.work / "outline.json").write_text("{}")  # a script written without a brief
    monkeypatch.setattr(pipeline, "get_script", REAL_GET_SCRIPT)
    before = film.files()

    with pytest.raises(RuntimeError, match="written without a brief"):
        film.run("--brief", str(brief), "--no-ai-video")

    assert film.record() is None and film.veos == []
    assert set(film.files()) - set(before) <= {"run_report.md"}, "nothing but the run's own report"


def test_a_refused_ai_video_leaves_the_record_off(film, tmp_path, monkeypatch):
    brief = tmp_path / "brief.md"
    brief.write_text("# a brief\n", encoding="utf-8")
    film.set_record(OFF)
    (film.work / "outline.json").write_text("{}")
    monkeypatch.setattr(pipeline, "get_script", REAL_GET_SCRIPT)
    before = stat_of(film.work / config.VEO_FILE)

    with pytest.raises(RuntimeError, match="written without a brief"):
        film.run("--brief", str(brief), "--ai-video")

    assert stat_of(film.work / config.VEO_FILE) == before and film.veos == []


def test_a_run_stopped_in_the_script_stage_keeps_the_record_it_wrote_and_its_marker_was_there(film, monkeypatch):
    seen = {}

    def writer_dies(topic, minutes, work, skip_critic, brief=None):
        seen["marker"] = [p.name for p in (work / "running").iterdir()]
        seen["record"] = (work / config.VEO_FILE).read_text()
        raise RuntimeError("the writer died")

    monkeypatch.setattr(pipeline, "get_script", writer_dies)

    with pytest.raises(RuntimeError, match="writer died"):
        film.run("--no-ai-video")

    assert seen["record"] == OFF and len(seen["marker"]) == 1, "written before the script stage, under the run's marker"
    assert film.record() == OFF


def test_the_record_is_written_atomically_so_a_crash_in_the_write_leaves_the_old_record_whole(film, monkeypatch):
    path = film.set_record(OFF)
    before = stat_of(path)
    real = Path.write_text

    def dies(self, text, *args, **kwargs):
        if config.VEO_FILE in self.name:
            real(self, text[:1], *args, **kwargs)  # half of it is on disk, in whatever file the writer chose
            raise OSError("disk full")
        return real(self, text, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", dies)

    with pytest.raises(SystemExit) as stop:  # P3-9 fix 1: said in words, not a traceback
        film.run("--ai-video")

    assert stop.value.code == 1
    monkeypatch.setattr(Path, "write_text", real)
    assert stat_of(path) == before, "the old record is whole"
    assert [p.name for p in film.work.iterdir() if config.VEO_FILE in p.name] == [config.VEO_FILE], "no half file left"


def test_a_run_that_is_on_by_default_writes_no_record_before_a_crash_either(film, monkeypatch):
    monkeypatch.setattr(pipeline, "get_script", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("died")))

    with pytest.raises(RuntimeError, match="died"):
        film.run()

    assert film.record() is None


def test_an_unchanged_record_is_not_rewritten_even_through_the_atomic_writer(film, monkeypatch):
    film.run("--no-ai-video")
    wrote = []
    real = pipeline._write_text
    monkeypatch.setattr(pipeline, "_write_text", lambda path, text: (wrote.append(Path(path).name), real(path, text))[1])

    film.run()
    film.run("--no-ai-video")

    assert config.VEO_FILE not in wrote


def test_script_only_with_no_ai_video_then_a_full_run_with_no_flag_makes_no_veo_request(film, out):
    film.run("--script-only", "--no-ai-video")
    assert film.record() == OFF and film.veos == []
    assert (film.work / "script.json").exists()
    out()

    film.run()

    assert film.veos == [] and "• ai video: off (recorded in the build)" in out()


def test_ai_video_with_estimate_on_an_off_build_prices_veo_and_changes_nothing_and_the_next_run_still_buys_none(film, out):
    path = film.set_record(OFF)
    before = stat_of(path)

    film.run("--ai-video", "--estimate")

    printed = out()
    assert film.estimates[-1]["veo"] > 0
    assert "• ai video: this build is recorded as off; this run would turn it on (--ai-video)" in printed
    assert stat_of(path) == before
    film.run()
    assert film.veos == [] and stat_of(path) == before


def test_ai_video_on_a_build_whose_veo_scene_failed_before_asks_only_with_retry_failed(film):
    film.script["scenes"][1]["visual_description"] = "veo refuses this"
    film.run("--ai-video")
    assert len(film.veos) == 2 and film.record() == ON
    film.clear_veos()

    film.run("--ai-video")
    assert film.veos == [], "the failed scene is not asked again, the made one is cached"

    film.run("--ai-video", "--retry-failed")
    assert len(film.veos) == 1


def test_ai_video_then_no_ai_video_switches_back_and_the_clip_stays_on_disk_unused(film, out):
    film.run("--ai-video")
    clips = sorted((film.work / "visuals").glob("ai_*.mp4"))
    assert len(clips) == 2 and film.record() == ON
    out()
    film.clear_veos()

    film.run("--no-ai-video")

    printed = out()
    assert SWITCH_OFF in printed and film.record() == OFF
    assert sorted((film.work / "visuals").glob("ai_*.mp4")) == clips, "a cached clip is never deleted"
    assert film.veos == []
    manifest = load_json(film.work / "manifest.json")
    assert [s["kind"] for s in manifest["scenes"]][:2] == ["still", "still"], "off skips even a clip already cached (D20)"


# --- the run report -------------------------------------------------------------------------------

def header_models(report: str) -> str:
    return re.search(r"^- \*\*Models:\*\* (.*)$", report, flags=re.M).group(1)


def next_steps(report: str) -> list[str]:
    return [line for line in report.split("## Next steps")[1].splitlines() if line.startswith("- ")]


def test_the_report_after_a_rerun_says_the_build_recorded_it_and_names_ai_video_as_the_way_back(film):
    film.run("--no-ai-video")
    first = film.report()
    assert header_models(first).endswith("(not allowed: --no-ai-video)")
    film.run()

    report = film.report()
    assert header_models(report).endswith(
        f"Veo `{config.VEO_MODEL}` (not allowed: recorded in the build (rerun with --ai-video to allow it))")
    assert "Veo not allowed (recorded in the build)" in report
    steps = [s for s in next_steps(report) if "not allowed" in s]
    assert steps == ["- 2 ai_video scenes did not get Veo because it was not allowed (recorded in the build); "
                     "rerun with --ai-video to use Veo (it costs money)."]


def test_the_report_with_off_and_no_key_names_the_record_and_the_missing_key_and_both_ways_out(film, monkeypatch):
    film.set_record(OFF)
    monkeypatch.setattr(config, "GOOGLE_API_KEY", "")

    film.run()

    report = film.report()
    assert header_models(report).endswith("(not allowed: recorded in the build; no GOOGLE_API_KEY either)"), \
        "without a key --ai-video alone would not allow Veo: no hint in the header (the next step names both)"
    steps = [s for s in next_steps(report) if "not allowed" in s]
    assert steps == ["- 2 ai_video scenes did not get Veo because it was not allowed (recorded in the build; "
                     "no GOOGLE_API_KEY either); rerun with --ai-video to use Veo (it costs money) and add "
                     "GOOGLE_API_KEY to .env."]


def test_the_report_with_the_flag_off_and_no_key_names_the_flag_and_the_key(film, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_API_KEY", "")

    film.run("--no-ai-video")

    assert header_models(film.report()).endswith("(not allowed: --no-ai-video; no GOOGLE_API_KEY either)")


def test_the_report_with_veo_on_and_no_key_blames_the_key_alone_and_asks_for_it(film, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_API_KEY", "")

    film.run()

    report = film.report()
    assert header_models(report).endswith("(not allowed: no GOOGLE_API_KEY)")
    steps = [s for s in next_steps(report) if "not allowed" in s]
    assert steps == ["- 2 ai_video scenes did not get Veo because it was not allowed (no GOOGLE_API_KEY); "
                     "add the key to .env to use Veo (it costs money)."]


def test_a_report_for_a_run_that_allowed_veo_says_allowed(film):
    film.run("--ai-video")

    assert header_models(film.report()).endswith(f"Veo `{config.VEO_MODEL}` (allowed)")


def test_recording_called_the_old_way_with_no_source_gives_the_old_reasons(film, monkeypatch, tmp_path):
    """The pinned calls of test_run_report.py pass only allow_veo: its meaning is unchanged."""
    work = tmp_path / "b"
    with run_report.recording(work, "A film", None, None, allow_veo=False) as run:
        assert run._veo_off() == "--no-ai-video"
    monkeypatch.setattr(config, "GOOGLE_API_KEY", "")
    with run_report.recording(work, "A film", None, None, allow_veo=False) as run:
        assert run._veo_off() == "no GOOGLE_API_KEY"


# --- neighbours: the seed record, the pilot tool, the paid caches -----------------------------------

def test_a_changed_brief_stamp_ends_the_seed_record_but_never_touches_the_veo_record(film):
    film.set_record(OFF)
    (film.work / config.SEED_FILE).write_text("/somewhere")
    before = stat_of(film.work / config.VEO_FILE)

    pipeline._stamp_brief(film.work, "a brief")

    assert not (film.work / config.SEED_FILE).exists()
    assert stat_of(film.work / config.VEO_FILE) == before


def test_no_paid_file_name_depends_on_the_record(film):
    """D9: audio, stills and clips of a build are named the same whatever the Veo choice."""
    film.run("--ai-video")
    names = sorted(str(p.relative_to(film.work)) for d in ("audio", "visuals") for p in (film.work / d).rglob("*") if p.is_file())
    film.run("--no-ai-video")
    after = sorted(str(p.relative_to(film.work)) for d in ("audio", "visuals") for p in (film.work / d).rglob("*") if p.is_file())

    assert set(names) <= set(after), "every file the on run made is still there, under the same name"
    assert ai_video.cache_path(film.script["scenes"][0], film.work / "visuals").exists()


def test_two_processes_choosing_at_once_leave_a_whole_record_and_never_a_half_one(film):
    film.work.mkdir(parents=True)
    stop, seen, errors = threading.Event(), set(), []

    def reader():
        while not stop.is_set():
            try:
                seen.add(pipeline._recorded_veo(film.work))
            except Exception as e:  # noqa: BLE001
                errors.append(e)

    def writer(choice, source):
        for _ in range(150):
            pipeline._record_veo(film.work, choice, source)

    watcher = threading.Thread(target=reader)
    watcher.start()
    writers = [threading.Thread(target=writer, args=args) for args in (("off", "--no-ai-video"), ("on", "--ai-video"))]
    for t in writers:
        t.start()
    for t in writers:
        t.join()
    stop.set()
    watcher.join()

    assert errors == [] and film.record() in (ON, OFF) and seen <= {None, "on", "off"}
    assert not list(film.work.glob("*.partial*")) and not list(film.work.glob("*.tmp*"))


def test_the_pickers_are_pure_and_say_where_the_choice_came_from():
    assert pipeline.pick_veo("on", "off") == ("on", "--ai-video")
    assert pipeline.pick_veo("off", "on") == ("off", "--no-ai-video")
    assert pipeline.pick_veo(None, "off") == ("off", "recorded in the build")
    assert pipeline.pick_veo(None, "on") == ("on", "recorded in the build")
    assert pipeline.pick_veo(None, None) == ("on", "default")


def test_the_record_holds_on_or_off_and_a_newline_and_a_ledger_of_nothing_is_added(film):
    film.run("--no-ai-video")

    assert (film.work / config.VEO_FILE).read_bytes() == b"off\n"
    assert not [e for e in (ledger.ledger_path().read_text().splitlines() if ledger.ledger_path().exists() else [])
                if '"google"' in e and "seconds" in e]


# --- the pilot tool (D34): copy does not carry the record, the printed commands carry the flag --------

def test_copy_does_not_carry_the_veo_record_and_the_printed_film_command_records_it_again(
        monkeypatch, tmp_path, media, small, real_google, capsys):
    monkeypatch.setattr(make_pilot, "TOPICS", tmp_path / "topics")
    world = World(monkeypatch, tmp_path, media)
    try:
        out = world.make("1")
        world.run(*world.pilot_argv(out))
        assert (world.build / "pilot-demo" / config.VEO_FILE).read_bytes() == b"off\n"
        capsys.readouterr()

        assert make_pilot.main(["copy", "pilot demo", "the film"]) == 0

        printed = capsys.readouterr().out
        assert not (world.build / "the-film" / config.VEO_FILE).exists(), "orchestrator decision: not carried"
        assert "--no-ai-video" in printed, "the printed commands carry the flag instead"
        world.forget()
        world.run(*world.film_argv())
        assert (world.build / "the-film" / config.VEO_FILE).read_bytes() == b"off\n"
    finally:
        world.release_all()
