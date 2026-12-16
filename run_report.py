"""run_report.md for every pipeline run (P2-3): what it cost, how long each stage took, how each
scene ended up, what QA said and what to look at next. The first live film is where prices, model
names and response shapes meet reality; when it stops or a scene falls back, this is the one file
that says what happened.

Built only from files the run already wrote (ledger, manifest, failures.json, review logs, the
QA report it was handed) and from timings kept in memory: no network, no paid call. Written in a
`finally`, so a run that stops says where and why, and never lets a failure of its own hide the
error that stopped the run. Free text goes through utils.redact."""
import fcntl
import json
import math
import os
import re
import shlex
import stat
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import NamedTuple

import assembly
import config
import failures as failure_log
import ledger
from agents import ai_video, image_agent
from utils import atomic_output, brief_key, load_json, log, redact

FILE = "run_report.md"
PARTIAL = ".partial-"  # a file being made: a marker is written under this name, then renamed
PREVIOUS = "run_report.prev.md"  # the report this run replaced: one is kept
STAGES = ("script", "narration", "visuals", "scene clips", "assembly", "metadata", "thumbnail", "QA")
PLAN_ORDER = ("ai_video", "still", "manim")  # best first: a scene fell back when it ended up later
USED = {"ai": "ai_video", "still": "still", "manim": "manim"}  # manifest kind -> script visual_type
FELL_BACK_TO = {"still": "a still", "manim": "Manim"}
# P3-8: the estimate's keys (estimate_cost) and the ledger's providers they are spent with
ESTIMATE_PROVIDER = {"claude": "anthropic", "elevenlabs": "elevenlabs", "images": "google", "veo": "google",
                     "thumbnail": "google"}
ESTIMATE_DIFF_EUR = 0.05  # a provider is listed when its ledger and its estimate differ by more than this
QA_UNITS = {"duration": "%", "loudness": "LU", "true_peak": "dB", "ducking": "dB"}  # the unit of a check's margin
RETRY, EDIT, AGAIN = ("`--retry-failed` asks again", "edit its visual_description in script.json for another picture",
                      "a rerun asks again")

_clock = time.perf_counter  # swapped in tests, for timings that can be compared
_current: "Run | None" = None


def _now() -> datetime:
    return datetime.now(timezone.utc)  # swapped in tests


def stage(name: str) -> None:
    """Mark the start of a pipeline stage; the previous one ends here. A no-op outside a run, so
    the functions that mark stages can be called on their own."""
    if _current is not None:
        _current.timeline.mark(name)


class _Timeline:
    """Wall-clock seconds per stage. The stages run one after another, so a stage lasts from its
    mark to the next mark, or to the end of the run: nothing has to be indented or wrapped, and the
    stage that was open when an error passed is the one the run stopped at."""

    def __init__(self):
        self.seconds: dict[str, float] = {}
        self.stopped_in: str | None = None
        self._open: str | None = None
        self._since = 0.0

    def mark(self, name: str) -> None:
        if name not in STAGES:
            raise ValueError(f"unknown stage {name!r}; the stages are {', '.join(STAGES)}")
        self.close()
        self._open, self._since = name, _clock()

    def close(self, stopped: bool = False) -> None:
        if self._open is not None:
            self.seconds[self._open] = self.seconds.get(self._open, 0.0) + _clock() - self._since
            if stopped:
                self.stopped_in = self._open
            self._open = None

    def finished(self, name: str) -> bool:
        return name in self.seconds and name != self.stopped_in


class Reason(NamedTuple):
    text: str
    hint: str | None = None
    veo_off: bool = False  # Veo was not allowed: a choice, not a problem


class Estimate(NamedTuple):
    """What `--estimate` would have said at the start of the run (estimate_cost's two answers), P3-8."""
    typical: dict[str, float]
    worst: dict[str, float]


@dataclass
class SceneRow:
    id: int
    concept: str
    planned: str  # the script's visual_type, "?" if the script has no such scene
    kind: str  # the manifest's: ai / still / manim
    reasons: list[Reason] = field(default_factory=list)
    review: str | None = None  # the manifest's still_review: the decision log this scene's still came from (P3-8)
    log: dict | None = None  # that log, when it could be read
    log_error: str | None = None  # the error's class, when it could not

    @property
    def used(self) -> str:
        return USED.get(self.kind, self.kind)

    @property
    def fell_back(self) -> bool:
        return self.planned in PLAN_ORDER and self.used in PLAN_ORDER and (
            PLAN_ORDER.index(self.used) > PLAN_ORDER.index(self.planned))


class Run:
    """What one run knows about itself. main() fills in `script`, `qa` and `outcome` as it goes;
    the rest of the report comes from the build folder."""

    def __init__(self, work: Path, run_id: str, topic: str, brief_path: Path | None, brief: str | None,
                 allow_veo: bool, veo_source: str = "default", veo_choice: str | None = None):
        self.work, self.run_id, self.topic = work, run_id, topic
        self.brief_path, self.brief, self.allow_veo = brief_path, brief, allow_veo
        # P3-9: where the Veo choice came from ("--no-ai-video", "--ai-video", "recorded in the build", "default"),
        # and the choice itself ("on" / "off"). None: the caller did not say, so what allow_veo and the key imply.
        self.veo_source, self.veo_choice = veo_source, veo_choice
        self.argv = sys.argv[1:]
        self.script: dict | None = None
        self.qa: dict | None = None
        self.thumbnail = None  # thumbnail.Outcome (P2-2), once the thumbnail stage has run
        self.outcome: str | None = None  # "script only"; otherwise worked out from error and qa
        self.error: BaseException | None = None
        self.timeline = _Timeline()
        self.started, self._t0, self.total_s = _now(), _clock(), 0.0
        # P3-8: what this run's assembly told us (assembly.level_observer): by scene id, last decision wins, and the film's
        self.voice_levels: dict[int, dict] = {}
        self.master_level: dict | None = None
        self.estimate: Estimate | str | None = None  # None: never asked; a str: why there is none

    # --- what the run tells us about itself (P3-8) ---

    def observe_level(self, kind: str, scene_id: int | None, decision: dict) -> None:
        """assembly.level_observer while this run records: a narration's level decision (by scene id: two scenes
        may share one narration file) or the film's master. Only listens."""
        if kind == "voice" and scene_id is not None:
            self.voice_levels[scene_id] = decision
        elif kind == "master":
            self.master_level = decision

    def make_estimate(self, compute: Callable[[bool], dict]) -> None:
        """What the run is about to buy, as `--estimate` would say it: compute(False) typical, compute(True) worst
        case. Free (no paid call, no write). Any Exception becomes a line in the report and never stops the run;
        Ctrl-C and SystemExit are not caught (the report then says the estimate was not made)."""
        self.estimate = "not made (stopped)"
        try:
            typical, worst = compute(False), compute(True)
            numbers = {k: float(v) for k, v in {**typical, **worst}.items()}
            if not all(math.isfinite(v) for v in numbers.values()):
                raise ValueError("not a number")
            self.estimate = Estimate({k: float(v) for k, v in typical.items()},
                                     {k: float(v) for k, v in worst.items()})
        except Exception as e:  # noqa: BLE001
            self.estimate = f"unavailable ({type(e).__name__})"

    # --- writing it ---

    def write(self) -> bool:
        """Never raises: a report that can't be written, or a console that has gone away (stdout
        piped to `head`), must not replace the error that stopped the run. The report this one
        replaces is kept as run_report.prev.md, so a refused or stopped rerun does not take the
        last finished run's QA and scene table with it. True if the report was written: the run's
        marker is taken away only then (S1)."""
        wrote = False
        try:
            text = self.render()  # first: if it fails, the old report stays where it is
            if (self.work / FILE).exists():
                os.replace(self.work / FILE, self.work / PREVIOUS)
            with atomic_output(self.work / FILE) as tmp:
                tmp.write_text(text, encoding="utf-8")
            wrote = True
            message = f"• run report: {self.work / FILE}"
        except Exception as e:  # noqa: BLE001
            message = f"• run report: could not write the run report ({type(e).__name__}: {e})"
        _say(message)
        return wrote

    def render(self) -> str:
        scenes = self._scene_rows()
        parts = [self._header(), self._costs(), self._timings(), self._scenes(scenes), self._audio(scenes), self._qa(),
                 self._next_steps(scenes)]
        return redact("\n".join(parts).rstrip() + "\n")

    # --- header ---

    def _stop(self) -> str | None:
        """Where and why the run stopped: 'visuals: ValueError: first line of the message'."""
        if self.error is None:
            return None
        message = redact(str(self.error)).strip().splitlines()
        first = message[0] if message else ""
        if len(first) > 300:
            first = first[:299] + "…"
        what = f"{type(self.error).__name__}: {first}" if first else type(self.error).__name__
        return f"{self.timeline.stopped_in or 'setup'}: {what}"

    def _outcome(self) -> str:
        if self.error is not None:
            return f"stopped at {self._stop()}"
        if self.outcome:
            return self.outcome
        return "finished, QA failed" if self.qa is not None and not self.qa.get("passed") else "finished"

    def _brief(self) -> str:
        if self.brief is None:
            return "none"
        where = f"`{self.brief_path}`" if self.brief_path is not None else f"kept copy `{self.work / config.BRIEF_FILE}`"
        return f"{where} (key {brief_key(self.brief)})"

    def _veo(self) -> str:
        if self.allow_veo:
            return "allowed"
        if self._veo_is_off() and self.veo_source == "recorded in the build" and ai_video.available():
            return f"not allowed: {self._veo_off()} (rerun with --ai-video to allow it)"
        return f"not allowed: {self._veo_off()}"

    def _veo_is_off(self) -> bool:
        """The choice was off (Veo was not allowed on purpose), not merely unusable for want of a key."""
        if self.veo_choice is not None:
            return self.veo_choice == "off"
        return not self.allow_veo and ai_video.available()

    def _veo_off(self) -> str:
        """Why Veo was not allowed: the flag or the record that said off, plus the missing key if there
        is none either; with the choice on, the missing key."""
        if not self._veo_is_off():
            return "no GOOGLE_API_KEY"
        why = "recorded in the build" if self.veo_source == "recorded in the build" else "--no-ai-video"
        return why if ai_video.available() else f"{why}; no GOOGLE_API_KEY either"

    def _thumbnail(self) -> str:
        """What the thumbnail came from, or why there is none; "not made" if the stage wasn't reached."""
        t = self.thumbnail
        if t is None:
            return "not made"
        if t.source == "picture":
            return f"the image model's picture with the title drawn on it (`{t.path.name}`)"
        if t.source == "frame":
            return _line(f"a frame of the film (`{t.path.name}`): {t.reason}", 300)
        return _line(f"none: {t.reason}", 300)

    def _header(self) -> str:
        title = _line((self.script or {}).get("title") or "not known yet")  # one line each: a newline in a title or a
        return "\n".join([                                                    # topic must not start an Outcome line
            f"# Run report: {_line(self.topic)}", "",
            f"- **Film:** {title}",
            f"- **Started:** {self.started:%Y-%m-%d %H:%M:%S} UTC",
            f"- **Outcome:** {self._outcome()}",
            *([f"- **Previous report:** `{PREVIOUS}` (the run before this one)"]
              if (self.work / FILE).exists() or (self.work / PREVIOUS).exists() else []),
            f"- **Command:** `python pipeline.py {shlex.join(self.argv)}`",
            f"- **Style:** {config.STYLE}",
            f"- **Brief:** {self._brief()}",
            f"- **Models:** Claude `{config.CLAUDE_MODEL}`, narration `{config.TTS_MODEL}`, "
            f"images `{config.IMAGE_MODEL}`, Veo `{config.VEO_MODEL}` ({self._veo()})",
            f"- **Thumbnail:** {self._thumbnail()}", ""])

    # --- costs ---

    def _costs(self) -> str:
        mine, film = ledger.entries(run=self.run_id), ledger.entries(film=self.work.name)
        every = ledger.entries()
        lines = ["## Costs", "",
                 f"Estimates from the spend ledger (`{ledger.ledger_path()}`), not invoices. This run is "
                 f"`{self.run_id}`; its entries carry that id.", "",
                 "| Provider | Calls | This run | This film, all runs |", "|---|---:|---:|---:|"]
        for provider in sorted({e["provider"] for e in mine + film}):
            this = [e for e in mine if e["provider"] == provider]
            lines.append(f"| {provider} | {len(this)} | {_eur(this)} | "
                         f"{_eur([e for e in film if e['provider'] == provider])} |")
        lines.append(f"| Total | {len(mine)} | {_eur(mine)} | {_eur(film)} |")
        spent = ledger.spent_eur()
        lines += ["", f"Ledger total: €{spent:.3f} of €{config.BUDGET_EUR:.3f} (€{config.BUDGET_EUR - spent:.3f} left)."]
        unowned = [e for e in every if "film" not in e]
        if unowned:
            lines.append(f"Ledger entries with no film (made before P2-3 or outside a run): {len(unowned)} "
                         f"({_eur(unowned)}); they count in the ledger total only.")
        lines += ["", *_guarded("Estimate at start", lambda: self._estimate_lines(mine))]
        return "\n".join(lines) + "\n"

    def _estimate_lines(self, mine: list[dict]) -> list[str]:
        """The estimate made before the script stage against this run's own ledger entries (P3-8)."""
        e = self.estimate
        if e is None:
            return ["Estimate at start: not made."]
        if not isinstance(e, Estimate):
            return [f"Estimate at start: {e}."]
        typical, worst = sum(e.typical.values()), sum(e.worst.values())
        spent = sum(x["est_cost_eur"] for x in mine)
        versus = f" ({_signed((spent - typical) / typical * 100, 0)}% of the estimate)" if round(typical, 3) else ""
        lines = [f"Estimate at start: €{typical:.3f} (worst €{worst:.3f}); this run's ledger: €{spent:.3f}{versus}."]
        estimated = Counter()
        for key, eur in e.typical.items():
            estimated[ESTIMATE_PROVIDER.get(key, key)] += eur
        booked = Counter()
        for x in mine:
            booked[x["provider"]] += x["est_cost_eur"]
        apart = [p for p in sorted(set(estimated) | set(booked)) if abs(booked[p] - estimated[p]) > ESTIMATE_DIFF_EUR]
        if apart:
            lines += ["", "| Provider | Estimated | Ledger |", "|---|---:|---:|"]
            lines += [f"| {_cell(p)} | €{estimated[p]:.3f} | €{booked[p]:.3f} |" for p in apart]
        return lines

    # --- timings ---

    def _timings(self) -> str:
        lines = ["## Timings", "", "| Stage | Time |", "|---|---:|"]
        for name in STAGES:
            if name not in self.timeline.seconds:
                lines.append(f"| {name} | not reached |")
            else:
                here = " (stopped here)" if name == self.timeline.stopped_in else ""
                lines.append(f"| {name} | {self.timeline.seconds[name]:.1f} s{here} |")
        lines.append(f"| Total | {self.total_s:.1f} s |")
        return "\n".join(lines) + "\n"

    # --- scenes ---

    def _scene_rows(self) -> list[SceneRow] | None:
        """The scenes as built, or None. The manifest is read only when this run wrote it (the
        scene clips stage finished): after a stop, the one on disk is an earlier run's."""
        if not self.timeline.finished("scene clips"):
            return None
        manifest = _load(self.work / "manifest.json")
        if manifest is None:
            return None
        script = self.script or _load(self.work / "script.json") or {}
        planned = {s["id"]: s for s in script.get("scenes", [])}
        recorded = _load(failure_log.path(self.work)) or {}
        rows = []
        for m in manifest["scenes"]:
            scene = planned.get(m["id"])
            row = SceneRow(m["id"], m["concept"], scene["visual_type"] if scene else "?", m["kind"],
                           review=m.get("still_review"))
            if scene and row.fell_back:
                row.reasons = self._reasons(scene, row, recorded)
            self._read_review(row)
            rows.append(row)
        return rows

    def _read_review(self, row: SceneRow) -> None:
        """The decision log of a scene that went through the still review (the manifest names it, P3-8). A log that
        cannot be read is said, never raised."""
        if not row.review:
            return
        try:
            log = load_json(self.work / row.review)
            attempts = log["attempts"]
            if not isinstance(attempts, list) or not all(isinstance(a, dict) for a in attempts):
                raise TypeError("attempts")
            if log.get("accepted") is not None and not isinstance(log["accepted"], str):
                raise TypeError("accepted")
            row.log = log
        except (OSError, ValueError, KeyError, TypeError) as e:
            row.log_error = type(e).__name__

    def _still_note(self, row: SceneRow) -> str | None:
        """What the scene's decision log says about its still, for the Note column."""
        if row.log_error:
            return f"reason unreadable ({row.log_error})"
        log = row.log
        if log is None:
            return None
        attempts = log["attempts"]
        if log.get("accepted"):
            at = next((i for i, a in enumerate(attempts, start=1) if a.get("still") == log["accepted"]), None)
            return (f"still: accepted on attempt {at} of {1 + config.STILL_REVIEW_RETRIES}" if at is not None
                    else "still: accepted (which attempt is not on file)")
        if not log.get("done"):
            return f"still: review not finished ({len(attempts)} attempts so far)"
        if any(x.text.startswith("still rejected") for x in row.reasons):
            return None  # the reason already says it, with the problems
        return f"still: rejected {len(attempts)} times"

    def _still_note_lines(self, row: SceneRow) -> list[str]:
        return [self._still_note(row) or ""]

    def _still_summary(self, rows: list[SceneRow]) -> str:
        """Attempts at stills, from the decision logs of the scenes that have one. A log is counted once however many
        scenes share it, and one that could not be read is left out of the count and said."""
        seen: dict[str, SceneRow] = {}
        for r in rows:
            if r.review and r.review not in seen:
                seen[r.review] = r
        readable = [r for r in seen.values() if r.log is not None]
        unreadable = sum(1 for r in seen.values() if r.log is None)
        extra = f" ({unreadable} unreadable)" if unreadable else ""
        if not readable:
            return f"Still attempts: none{extra}."
        counts = [(len(r.log["attempts"]), r.id) for r in readable]
        total = sum(n for n, _ in counts)
        most, scene = max(counts, key=lambda c: (c[0], -c[1]))
        return (f"Still attempts: {total} for {len(readable)} stills (most: {most}, scene {scene}){extra}. "
                "Counted from the decision logs, which may also hold attempts of earlier runs.")

    def _reasons(self, scene: dict, row: SceneRow, recorded: dict) -> list[Reason]:
        """Why the scene did not get what the script planned, from what the pipeline left on disk.
        Transient errors, the Veo daily cap and a failed review call are not recorded (D19), so a
        scene with nothing on file says so instead of guessing."""
        visuals = self.work / "visuals"
        try:
            out = []
            if row.planned == "ai_video":
                failed = recorded.get(ai_video.cache_path(scene, visuals).stem)
                if not self.allow_veo:
                    out.append(Reason(f"Veo not allowed ({self._veo_off()})", veo_off=True))
                elif failed:
                    out.append(Reason(f"Veo failed: {failed['error']}", RETRY))
                else:
                    out.append(Reason("Veo: no failure on file (a transient error or the daily cap, which "
                                      "are not recorded; see the console log)", AGAIN))
            if row.used == "manim":
                failed = recorded.get(image_agent.next_still(scene, visuals).stem)
                review = image_agent.review_log(scene, visuals)
                if not image_agent.available():
                    out.append(Reason("no image model (no GOOGLE_API_KEY)"))
                elif failed:
                    out.append(Reason(f"image model failed: {failed['error']}", RETRY))
                elif review and review.get("done") and review["accepted"] is None and review["attempts"]:
                    problems = "; ".join(review["attempts"][-1]["problems"])
                    out.append(Reason(f"still rejected {len(review['attempts'])} times: {problems}", EDIT))
                else:
                    out.append(Reason("image model: no failure or rejection on file (a failed review call "
                                      "is not recorded; see the console log)", AGAIN))
            return out
        except (OSError, ValueError, KeyError, TypeError) as e:
            return [Reason(f"reason unreadable ({type(e).__name__})")]

    def _scenes(self, rows: list[SceneRow] | None) -> str:
        if rows is None:
            return "## Scenes\n\nNot reached: this run built no scene clips.\n"
        used = Counter(r.kind for r in rows)
        falls = Counter((r.planned, r.used) for r in rows if r.fell_back)
        by_plan = sorted(falls.items(), key=lambda kv: [PLAN_ORDER.index(x) for x in kv[0]])
        fallbacks = "; ".join(f"{a} → {b}: {n}" for (a, b), n in by_plan) or "none"
        lines = ["## Scenes", "",
                 f"Used: {', '.join(f'{used[k]} {k}' for k in USED if used[k])}. Fallbacks: {fallbacks}.",
                 "", *_guarded("Still attempts", lambda: [self._still_summary(rows), ""]),
                 "| Scene | Concept | Planned | Used | Note |", "|---:|---|---|---|---|"]
        for r in rows:
            still = _guarded("still note", partial(self._still_note_lines, r))[0]
            note = "; ".join(x for x in [*(x.text for x in r.reasons), still] if x)
            lines.append(f"| {r.id} | {_cell(r.concept)} | {_cell(r.planned)} | {_cell(r.kind)} | {_cell(note, 240)} |")
        return "\n".join(lines) + "\n"

    # --- audio (P3-8) ---

    def _audio(self, rows: list[SceneRow] | None) -> str:
        """How hard the levelling worked, from what assembly told this run (never from files an earlier run left)."""
        if not self.timeline.finished("scene clips"):
            return "## Audio\n\nNot reached: this run built no scene clips.\n"
        lines = _guarded("Audio", lambda: self._audio_lines(rows))
        return "\n".join(["## Audio", "", *(f"- {line}" for line in lines)]) + "\n"  # a list: one line each in any viewer

    def _audio_lines(self, rows: list[SceneRow] | None) -> list[str]:
        levels = self.voice_levels
        if not levels:
            lines = ["Narrations limited: unknown (no narration level was reported to this run)."]
        else:
            n = len(rows) if rows is not None else len(levels)
            limited = sorted(i for i, d in levels.items() if d.get("limited") is True)
            unknown = sorted(i for i, d in levels.items() if not isinstance(d.get("limited"), bool))
            head = f"Narrations limited: {len(limited)} of {n}"
            head += f" ({len(unknown)} unknown)" if unknown else ""
            head += f" (levels reported for {len(levels)} of them)" if len(levels) != n else ""
            lines = [head + "."]
            if limited:
                boosts, missing = [], []
                for i in limited:
                    d = levels[i]
                    gain, measured = _number(d.get("gain_db")), _number(d.get("measured_lufs"))
                    if gain is None or measured is None:
                        missing.append(i)
                    else:
                        boosts.append((gain - round(config.VOICE_LUFS - measured, 2), i))
                unknown_boost = f"; unknown for scenes {', '.join(map(str, missing))}" if missing else ""
                if boosts:
                    boost, scene = max(boosts, key=lambda b: (b[0], -b[1]))
                    lines.append(f"Largest make-up boost: +{round(boost, 2):g} dB of the +{config.LEVEL_MAX_BOOST_DB:g} dB "
                                 f"cap (scene {scene}){unknown_boost}.")
                else:
                    lines.append(f"Largest make-up boost: unknown{unknown_boost}.")
            off, no_reading, silent = [], [], []
            for i in sorted(levels):
                measured = _number(levels[i].get("measured_lufs"))
                if measured is not None and measured <= assembly.SILENT_LUFS:
                    silent.append(i)  # nothing to level: _level_decision leaves it alone, so it is no miss of the target
                    continue
                reading = _number(levels[i].get("levelled_lufs"))
                if reading is None:
                    no_reading.append(i)
                elif assembly._miss(reading, config.VOICE_LUFS) > config.LEVEL_MAX_ERR_LU:
                    off.append(f"{i} ({reading:g} LUFS)")
            said = f"Off target by more than {config.LEVEL_MAX_ERR_LU:g} LU: {', '.join(off) if off else 'none'}"
            said += f"; no levelled reading for scenes {', '.join(map(str, no_reading))}" if no_reading else ""
            lines.append(said + ". A narration that is not limited is taken as on target: its level is set, not measured.")
            if silent:
                lines.append(f"Silent (left as is): scenes {', '.join(map(str, silent))}.")
        m = self.master_level
        if m is None:
            lines.append("Master: not reached.")
        else:
            gain, levelled = _number(m.get("gain_db")), _number(m.get("levelled_lufs"))
            limiter = {True: "yes", False: "no"}.get(m.get("limited"), "unknown")
            lines.append(f"Master: gain {_signed(gain, 2) if gain is not None else 'unknown'} dB, limiter {limiter}, "
                         f"levelled to {f'{levelled:g}' if levelled is not None else 'unknown'} LUFS "
                         f"(target {config.TARGET_LUFS:g}).")
        return lines

    # --- QA ---

    def _qa(self) -> str:
        if self.qa is None:
            return "## QA\n\nNot run.\n"
        lines = ["## QA", "", f"{'PASSED' if self.qa.get('passed') else 'FAILED'} `{self.qa.get('video', '')}`"]
        checks = self.qa.get("checks", {})
        if checks:
            lines += ["", "| Check | Result | Value | Target | Margin | Detail |", "|---|---|---|---|---|---|"]
            for name, c in checks.items():
                value = "n/a" if c.get("value") is None else c["value"]
                lines.append(f"| {_cell(name)} | {'ok' if c['passed'] else 'FAIL'} | {_cell(value)} | "
                             f"{_cell(c.get('target', ''))} | {_cell(_margin_text(name, c))} | {_cell(c.get('detail', ''))} |")
            lines += _guarded("Closest to its limit", lambda: self._closest(checks))
        return "\n".join(lines) + "\n"

    def _closest(self, checks: dict) -> list[str]:
        """The check nearest to failing, or a failed one: a failed check is always named first (the worst of them),
        then the passed check with the least room in proportion to what its limit allows."""
        scales = {"duration": config.QA_DURATION_TOL * 100, "loudness": config.QA_LOUDNESS_TOL_LU,
                  "true_peak": 1.0,  # QA_MAX_TRUE_PEAK_DBTP is a ceiling, not a width: a dB is the yardstick
                  "ducking": config.QA_MIN_DUCKING_DB}

        def rank(item):
            name, c = item
            m = _margin(c)
            scale = scales.get(name) or abs(_number(c.get("limit")) or 0) or 1.0
            return (bool(c["passed"]), m is None, m / scale if m is not None else 0.0)

        named = [(n, c) for n, c in checks.items() if not c["passed"] or _margin(c) is not None]
        if not named:
            return []
        name, c = min(named, key=rank)
        what = _margin_text(name, c) if _margin(c) is not None else "failed, no margin"
        return ["", f"Closest to its limit: {name} ({what})."]

    # --- next steps ---

    def _next_steps(self, rows: list[SceneRow] | None) -> str:
        steps = []
        if isinstance(self.error, KeyboardInterrupt):
            # P1-20: the Veo clause only for a run that could buy Veo; with Veo not allowed there is no such job
            veo = ("; a Veo job abandoned on Ctrl-C is counted as paid, and a rerun asks Veo again"
                   if self.allow_veo else "")
            steps.append(f"Stopped by Ctrl-C at {self.timeline.stopped_in or 'setup'}; rerun the same command "
                         f"to resume (nothing finished is bought again{veo})")
        elif self.error is not None:
            steps.append(f"Stopped at {self._stop()}; see the error above (finished work stays cached)")
        elif self.outcome == "script only":
            steps.append("Review and edit script.json, then rerun without --script-only.")
        for name, c in (self.qa or {}).get("checks", {}).items():
            if not c["passed"]:
                value = "n/a" if c.get("value") is None else c["value"]
                detail = f"; {c['detail']}" if c.get("detail") else ""
                steps.append(f"QA check `{name}` failed: {value} (target {c.get('target', '')}{detail})")
        for r in rows or []:
            why = [x for x in r.reasons if not x.veo_off]
            if r.fell_back and why:
                hints = list(dict.fromkeys(x.hint for x in why if x.hint))
                steps.append(f"Scene {r.id} fell back to {FELL_BACK_TO.get(r.used, r.used)}: "
                             + "; ".join([x.text for x in why] + hints))
        if self.thumbnail is not None and self.thumbnail.source != "picture":
            what = "a frame of the film" if self.thumbnail.source == "frame" else "not made"
            steps.append(f"Thumbnail is {what}: {self.thumbnail.reason}"
                         + (f"; {self.thumbnail.hint}" if self.thumbnail.hint else ""))
        off = sum(1 for r in rows or [] if any(x.veo_off for x in r.reasons))
        if off:
            if self._veo_is_off():
                fix = ("rerun with --ai-video to use Veo (it costs money)"
                       + ("" if ai_video.available() else " and add GOOGLE_API_KEY to .env"))
            else:
                fix = "add the key to .env to use Veo (it costs money)"
            steps.append(f"{off} ai_video scene{'s' if off != 1 else ''} did not get Veo because it was "
                         f"not allowed ({self._veo_off()}); {fix}")
        if not steps:
            return "## Next steps\n\nNone: the run finished, QA passed and no scene fell back.\n"
        return "\n".join(["## Next steps", ""] + [f"- {_line(s)}." for s in steps]) + "\n"


def _guarded(title: str, build: Callable[[], list[str]]) -> list[str]:
    """Lines for a report section that is only information (P3-8): when they can't be made the report says so (D26)
    instead of raising, so it still tells where and why the run stopped."""
    try:
        return build()
    except Exception as e:  # noqa: BLE001
        return [f"{title}: unavailable ({type(e).__name__})."]


def _number(x) -> float | None:
    """A finite number from a file, or None (a missing field, a string, NaN, a bool)."""
    return float(x) if isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x) else None


def _signed(x: float, places: int) -> str:
    """+1.20 / −0.30 with a true minus sign; what rounds to zero is +0, never −0."""
    text = f"{abs(x):.{places}f}"
    return ("−" if x < 0 and float(text) else "+") + text


def _margin(c: dict) -> float | None:
    return _number(c.get("margin"))


def _margin_text(name: str, c: dict) -> str:
    """A check's margin to its limit, `+0.80 LU`, `−0.30 dB` or `—` when it has none. The sign follows whether the
    check passed, never the rounding: a failed check does not show `+` however small its shortfall."""
    m = _margin(c)
    if m is None:
        return "—"
    unit = QA_UNITS.get(name, "")
    return f"{'+' if c.get('passed') else '−'}{abs(m):.2f}" + (f" {unit}" if unit else "")


def _load(path: Path):
    """A JSON file, or None when it is missing or unreadable: the report is for the runs that
    went wrong, and a corrupt file may be what went wrong."""
    try:
        return load_json(path)
    except (OSError, ValueError):
        return None


def _eur(entries: list[dict]) -> str:
    return f"€{sum(e['est_cost_eur'] for e in entries):.3f}"


def _line(text, limit: int = 600) -> str:
    """Free text on one line, redacted before it is cut so a key can't be left half-visible."""
    text = " ".join(redact(str(text)).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _cell(text, limit: int = 200) -> str:
    """One table cell: on one line, `|` escaped."""
    return _line(text, limit).replace("|", "\\|")


FINISHED = ("finished", "finished, QA failed")  # the Outcome lines of a run that went to the end
_OUTCOME = re.compile(r"^- \*\*Outcome:\*\* (.*)$", re.M)


def last_outcome(work: Path) -> str | None:
    """The Outcome line of the build's run_report.md ("finished", "stopped at visuals: ...", "script
    only"), or None if there is no readable report."""
    try:
        header = (work / FILE).read_text(encoding="utf-8").split("\n## ", 1)[0]
    except (OSError, UnicodeDecodeError):
        return None
    found = _OUTCOME.search(header)
    return found.group(1).strip() if found else None


def _say(message: str) -> None:
    """One console line that can never raise (a console that has gone away must not stop a run or hide its error)."""
    try:
        log(message)
    except OSError:
        pass


def running_folder_problem(work: Path) -> str | None:
    """Why this build cannot hold run markers, or None: build/<slug>/running must be a real folder this user
    can write to (not a file, not a link of any kind). pipeline.main asks before anything is made."""
    folder = work / config.RUNNING_DIR
    try:
        mode = os.lstat(folder).st_mode
    except FileNotFoundError:
        return None
    except OSError as e:
        return f"{folder} cannot be read ({type(e).__name__}); fix it, then run again"
    if not stat.S_ISDIR(mode):
        return f"{folder} is not a folder; remove it, then run again"
    if not os.access(folder, os.W_OK | os.X_OK):
        return f"{folder} is a folder this user cannot write to; fix its permissions, or remove it, then run again"
    return None


def mark_running(work: Path, run_id: str) -> int:
    """Say a run is in progress here, before anything is made: build/<slug>/running/<run id>.json (pid, start,
    run: information only; nothing decides on them). The file is written under a .partial- name, locked with
    flock, and renamed, so the final name never exists unlocked (a flock sits on the inode and survives the
    rename). The returned descriptor is kept open for the whole run: a run that ends cleanly removes the file,
    one that is killed leaves it, and the kernel drops its lock with the process, so a marker nobody holds is a
    run that was stopped. The descriptor is not inheritable (a child that outlived us would hold the lock), and
    it is flock, never lockf or fcntl locks, which any close of any descriptor of the file drops."""
    problem = running_folder_problem(work)
    if problem:
        raise RuntimeError(problem)
    folder = work / config.RUNNING_DIR
    final = folder / f"{run_id}.json"
    tmp = folder / f"{run_id}.json{PARTIAL}{os.getpid()}"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_CLOEXEC, 0o644)
    except OSError as e:
        raise RuntimeError(f"{folder} cannot be written to ({type(e).__name__}: {e}); fix it, then run again") from e
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError as e:  # a disk without locks: the film is never blocked by the pilot tool's marker
            _say(f"• run marker: this disk cannot lock files ({type(e).__name__}: {e}); the marker is written "
                 "but not held, so scripts/make_pilot.py copy cannot tell whether this run is going")
        data = json.dumps({"pid": os.getpid(), "started": _now().isoformat(timespec="seconds"), "run": run_id}).encode()
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
        os.fsync(fd)
        os.replace(tmp, final)
    except BaseException:
        os.close(fd)
        tmp.unlink(missing_ok=True)
        raise
    return fd


def clear_running(work: Path, run_id: str, fd: int, wrote: bool) -> None:
    """The end of a run. Its report was written: remove its own marker (only that name), then let go of the lock.
    It was not (the report could not be written, or the run was interrupted while writing it): leave the marker,
    unlocked, so copy says the run did not finish instead of trusting the report of the run before. Never raises
    (a failed unlink is said, never hides the run's own error); the descriptor is closed last, after the unlink,
    so there is no moment with the name present and unlocked and the run's report not yet its own."""
    try:
        if wrote:
            try:
                os.unlink(work / config.RUNNING_DIR / f"{run_id}.json")
            except FileNotFoundError:
                pass
            except OSError as e:
                _say(f"• run marker: could not remove {work / config.RUNNING_DIR / f'{run_id}.json'} "
                     f"({type(e).__name__}: {e}); it is safe to delete")
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


@contextmanager
def recording(work: Path, topic: str, brief_path: Path | None, brief: str | None,
              allow_veo: bool, veo_source: str = "default", veo_choice: str | None = None) -> Iterator[Run]:
    """Attribute the run's ledger entries to this film, time its stages and write the report when
    the block ends, however it ends (an error, Ctrl-C, a normal return). While it runs, the build has
    this run's marker (mark_running), which is removed after the report is written."""
    global _current
    with ledger.attribute_to(work.name) as run_id:
        marker = mark_running(work, run_id)  # P3-7: what scripts/make_pilot.py reads to know a pilot is still going
        wrote = False
        try:
            run = _current = Run(work, run_id, topic, brief_path, brief, allow_veo, veo_source, veo_choice)
            assembly.level_observer = run.observe_level  # P3-8: the run hears each level decision, until it ends
            try:
                yield run
            except BaseException as e:
                run.error = e
                raise
            finally:
                _current = assembly.level_observer = None
                run.timeline.close(stopped=run.error is not None)
                run.total_s = _clock() - run._t0
                wrote = run.write()
        finally:
            clear_running(work, run_id, marker, wrote)  # after the report: a copy that sees no marker finds the finished report
