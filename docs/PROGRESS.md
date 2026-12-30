# Progress log

## 2026-09-27 BASELINE Handoff from claude.ai chat
CHANGED — Initial codebase, offline tests (`tests/`), Makefile gate, Claude Code setup.
CHECKED — `make check`: ruff clean, 6 tests pass (assembly timing, formats, crossfade
arithmetic, music bed length, final loudness, chapter flow + caching with Claude mocked).
Manim render path verified with a real render (1080p30). Voice ducking ~10 dB and
seamless music loop measured by hand (see DECISIONS D2, D6).
ASSUMED — Budget default €10 for live calls; Imagen for stills; ~120 wpm pacing.
DIVERGED — none
NEXT — P0-1 (cache bug). Not verified live: Imagen model name/response, ElevenLabs
`speed`, Veo model name, current Claude model name.

## 2026-09-27 P0-1 Content-hash cache keys
CHANGED — `utils.py`: `content_key`, `file_hash`, `atomic_output` (write to `.partial`, then
rename), `is_fresh`/`stamped_output` (`<name>.key` stamps). `agents/voice.py`, `image_agent.py`,
`ai_video.py`, `manim_agent.py`: outputs named by a hash of their inputs in `audio/` and
`visuals/`; Manim class name fixed (`DocScene`) so the scene id isn't in the brief.
`assembly.py`: clips named by hash of visual bytes + narration bytes + exact filters/encode args;
`narrated.mp4` and the final video rebuilt when their stamp doesn't match (the final was
previously re-mixed on every run). `agents/music.py`: bed and placeholder pad stamped.
`pipeline.py`: `render_film()` split out of `main()`; writes `manifest.json` (scene → files);
`get_script` tracks a hash of outline + chapters in `script.meta.json`: chapter edits
rebuild script.json, hand edits to script.json are kept, edits to both raise.
`config.ASPECT_RATIO` added. Tests: `tests/test_cache.py` (5), 3 new in
`tests/test_script_flow.py`; `test_assembly.py` passes a directory to `build_scene_clip`.
README cache section, DECISIONS D9, `.claude/agents/video-qa.md` path updated.
CHECKED — verified: red run first (after only extracting `render_film`): the 4 original
test_cache tests failed on their assertions (stale mp3 reused after an edit; after inserting
a scene the old code paid for the wrong text; final re-mixed on an unchanged rerun; Manim keyed
by id) and 2 of 3 script-flow tests failed (chapter edits ignored; no conflict detection).
Now `make check`: ruff clean, 14 passed (60 s; was 6 passed, 34 s). Reviewer subagent: no
Critical; its mutation runs (TTS key without text, narrated/final rebuilt only when missing,
still key with scene id) each broke a test. Its 6 applicable warnings fixed; a same-length
narration edit test was added and verified to fail when the narration hash is dropped from
the clip key.
ASSUMED — A narration edit should not re-buy an unchanged still/Veo clip, so their keys leave
out type and target length (the generators never see them). Manim keys include the whole
brief, so a Manim scene's visual IS regenerated when its narration changes (paid Claude call).
When script.json exists without a meta file (older build), it is adopted as the baseline.
DIVERGED — (1) BACKLOG listed "visual_description + type + target length" for visual keys;
still/Veo keys use prompt + model + aspect only, for the reason above (recorded in D9).
(2) Git: CLAUDE.md says commit on `auto/dev` and never push. This runs in a cloud session
whose container is discarded, set up to develop and push on `claude/new-project-setup-b6eeid`
in the `Beastro12/Mise` repo (project in `edu_video/`). Commits go there and are pushed to
that branch only (no PR, nothing merged); without the push the work would be lost.
NEXT — P0-2 (spend ledger). Risks found: P0-5 (verified A/V drift bug, pre-existing) and P0-6
(Imagen 4 and Veo 3.0 retired per secondary sources, not verified) added to BACKLOG. Reviewer
suggestion not taken: keying `narrated.mp4` by clip names instead of hashing ~1 GB of clips per
run; kept byte hashes for robustness (measure the cost at the first long render).

## 2026-09-27 P0-2 Spend ledger and hard cap
CHANGED — New `ledger.py`: `check()` before every paid call (raises `BudgetExceeded` when
spent + this call > `BUDGET_EUR`), `record()` appends `{time, provider, model, units,
est_cost_eur}` to `build/ledger.jsonl` after success; price helpers. `config.py`: `BUDGET_EUR`
from env (default 10, must be finite ≥ 0), prices marked "verify", `EST_*` sizes; `BUILD_DIR`
and `MUSIC_DIR` anchored to the project folder. `agents/llm.py`: one `_create()` that checks
(estimated input + full `max_tokens`) and records actual token usage. `voice.py`,
`image_agent.py`, `ai_video.py`: check + record; `cache_path()` helpers (also Manim). A Veo
timeout is recorded as spent. `pipeline.py`: `make_visual` re-raises `BudgetExceeded` instead
of falling back; `estimate_cost()` (cache-aware, typical and worst case) and `--estimate`.
`tests/conftest.py`: autouse guard: per-test build dir, and Anthropic (class level), requests,
google-genai blocked unless a test mocks them. `tests/test_budget.py` (13 tests). README
"Money" section, `.env.example`, DECISIONS D10, NEEDS_PIETRO.md (new).
CHECKED — verified: `make check` ruff clean, 27 passed (60 s). Mutations each fail a test:
no re-raise in the Veo or still branch; no TTS pre-check; `atmospheric=False` in the estimate;
`skip_critic` ignored; the old env test body with a fake `.env` `BUDGET_EUR=20` (the fixed
one passes). `--estimate` for 15 min: €2.06 typical / €3.94 worst without a Google key;
€16.87 with one (Veo €14.72). Run from another cwd it creates no `build/` there. Reviewer
subagent: 1 Critical (env test broke once `.env` sets `BUDGET_EUR`) fixed; warnings fixed
or logged (P0-7 Veo daily cap; P1-5 must reserve under a lock).
ASSUMED — The cap is cumulative across all runs (CLAUDE.md: "only if the spend ledger shows
budget left"). Failed calls aren't billed (not recorded), except Veo timeouts. Prices from
secondary sources (Claude: Anthropic's own model table): not verified. USD→EUR 0.92.
DIVERGED — Git branch as in P0-1. The reviewer's suggestions to add a CLAUDE.md rule and
deny rules to `.claude/settings.json` were not applied: those are Pietro's to change, and
are written up in NEEDS_PIETRO.md.
NEXT — P0-3 (live smoke): keys are missing in this environment, so it will be logged and
marked blocked. Then P0-4 (retries: Anthropic SDK `max_retries`, google-genai
`HttpRetryOptions`, own helper for ElevenLabs).

## 2026-09-27 P0-3 Live smoke test — BLOCKED (no keys)
CHANGED — `tests/test_live.py` (marked `live`): seeds a 1-chapter, 1-minute outline, runs the
real writer + critic + render with `allow_veo=False` into `build/smoke-test/` (spend goes to
the real ledger), then checks: Claude model in the ledger, an ElevenLabs call succeeded with
`speed` in voice_settings, at least one still came from `IMAGE_MODEL` (not all fell back to
Manim), film length 30-150 s. NEEDS_PIETRO.md: keys + network hosts. BACKLOG: P0-3 `[~]`.
CHECKED — verified: `pytest -m live tests/test_live.py` → 4 skipped ("missing ..."); `make
check` deselects it (27 passed). Key presence checked with `test -n`, values never printed.
Not verified: anything live.
ASSUMED — Seeding outline.json is how to get "1 chapter": the outline agent is told to plan
4-6 chapters, so `--minutes 1` alone wouldn't give one.
DIVERGED — The reviewer subagent was not run for this blocked task; `tests/test_live.py` is
included in the P0-4 review instead (it adds no offline code path).
NEXT — P0-4. One blocked task so far (stop rule: 3 in a row).

## 2026-09-27 P0-4 Retry with backoff on transient errors
CHANGED — `config.py`: MAX_RETRIES=4, RETRY_BASE_S/RETRY_JITTER_S/RETRY_MAX_S, GOOGLE_TIMEOUT_S.
`agents/llm.py`: `make_client()` with the SDK's `max_retries=4`. New `agents/google_client.py`:
one client with `HttpRetryOptions` + request timeout; `start_job_options()` retries only 429
for the Veo POST. New `retries.py`: `call()` with jittered exponential backoff, honours
`Retry-After` (clamped to 0..RETRY_MAX_S), `is_transient()` (TransientError, requests timeouts
and connection errors, google-genai 408/429/5xx, httpx timeouts/connect errors).
`agents/voice.py`: ElevenLabs POST through `retries.call`. `agents/image_agent.py`,
`ai_video.py`: client from `google_client`; Veo uses `source=GenerateVideosSource` (the
`prompt=` form is deprecated), records a started job it loses while polling as spent, and
retries the download (the SDK's retry loop skips downloads). `tests/test_retries.py` (19),
conftest `real_anthropic` / `real_google` fixtures (lift one guard each, for mock-transport
tests), fakes accept the new kwargs. `requirements*.txt`: floors raised to the tested versions
(anthropic 1.8, google-genai 2.25); httpx/httpx2 declared for tests. D11. test_live: €1 cap
per run and named failures. Doc backticks unescaped (a quoted-heredoc slip in earlier entries).
CHECKED — verified: red run first: Claude stopped after 3 attempts (SDK default), ElevenLabs
raised on the first 429. The two Google tests failed for another reason at first:
google-genai 2.25.0 refuses `generate_images` in API-key mode before sending anything (now in
P0-6); they were retargeted at `generate_content`/Veo. `make check`: ruff clean, 46 passed, no
warnings. Reviewer subagent: no Critical; its mutations (no retry options, default retries,
400 treated as transient, Retry-After ignored, no jitter/growth, no timeout retry) each fail a
test; `real_*` fixtures made 0 socket connects. My mutations after its warnings, each caught:
Veo POST retried on 5xx, lost job unrecorded, download unretried, no timeout, negative
Retry-After.
ASSUMED — A Veo 5xx on start may mean the job was accepted (hence no retry); a job lost while
polling is billed. GOOGLE_TIMEOUT_S=120 is enough for one image or a clip download.
DIVERGED — Anthropic retries use the SDK's own backoff curve (0.5 s → 8 s), not RETRY_BASE_S/
RETRY_MAX_S: reimplementing the SDK's loop would duplicate it (D11).
NEXT — P0-5 (A/V drift): root cause and fix already measured (adelay before loudnorm).
Reviewer note kept for later: a Google-image success-after-retry ledger test belongs in P0-6.

## 2026-09-27 P0-5 Scene audio loses its lead-in; narration drifts ahead of the visuals
CHANGED — `assembly.py`: scenes are whole video frames (`scene_frames`), audio exactly
frames × 1600 samples (`adelay` → `loudnorm` → `asetpts=N/SR/TB` → `apad`/`atrim`), video
capped with `-frames:v`; `crossfade_concat` counts offsets in whole frames
(`xfade_offsets`) and trims each clip's audio to its video before `acrossfade`; `add_music` re-stamps after `loudnorm` and cuts
to the video length. `utils.video_duration`. `config.AUDIO_RATE` (48000, divisible by FPS),
used by assembly and music. Tests: `decoded_audio`/`onset_s` helpers in conftest; per-clip
timing over 4 narration lengths × still/manim; a 12-scene chain; final mix at two lengths.
DECISIONS D12.
CHECKED — verified: red first (clip decoded 3.883 s vs 4.44 s target; narrated audio 10.26 s
vs video 11.93 s). My first fix (only moving `adelay` before `loudnorm`) passed the fixture
lengths; the reviewer subagent marked it Critical with evidence that `loudnorm` itself skips
timestamps (19 of 43 lengths short by up to 87 ms; 1.06 s drift over 40 scenes). I reproduced
it (3.06 / 3.344 s narrations lost 27 / 40 ms) before changing code, then fixed the rest.
Mutations, each caught: no re-stamp in the scene chain; no audio trim in the crossfade; no
re-stamp in the final mix (lost 39-75 ms at most lengths, measured); HEAD's assembly.py.
Re-review: no Critical; 44 lengths within one AAC frame, onset drift ≤ 7 ms over 40 scenes
(was −1.06 s). Its one Warning (offsets printed to 3 decimals start some fades a frame late)
fixed with a red-first test. `make check`: 54 passed. Voice level −18.2 LUFS vs −18.6 before (target −18; test tone).
ASSUMED — Up to one extra frame (33 ms) per scene is acceptable pacing-wise.
DIVERGED — Acceptance said "decoded audio equals the video duration (±1 AAC frame)"; met
literally now (it wasn't with the first fix, which compared to the `-t` target instead).
NEXT — P0-6 (Google model retirements). Then P0-7 (Veo daily cap), then P1. New: P1-8
(closing fade also dims the last narration, from the review). `pipeline.py` now builds the
bed to the video length, not the container's.

## 2026-09-27 P0-6 Google model retirements: stills and Veo defaults
CHANGED — `agents/image_agent.py`: stills via `generate_content` on `IMAGE_MODEL`
(`response_modalities=["IMAGE"]`, `ImageConfig(aspect_ratio, image_size)`); last finished (non-"thought") inline image is used; non-PNG answers converted to PNG with FFmpeg inside `atomic_output`; no image →
RuntimeError → Manim fallback (D7); cache key adds `IMAGE_SIZE`. `config.py`: `IMAGE_MODEL`
`gemini-3.1-flash-image`, `IMAGE_SIZE` 1K, `VEO_MODEL` `veo-3.1-generate-preview`,
`IMAGE_USD_PER_IMAGE` per size (1K 0.067) — all "verify"; the AFC log noise is off. `.env.example`, README, D13, NEEDS_PIETRO (smoke run
now worthwhile). New `tests/test_images.py` (5, real SDK on a mock transport); opt-in `live_veo` test; fakes in
test_cache/test_budget moved to `generate_content`. (Veo's `source=` call landed in P0-4.)
CHECKED — verified: red first: both success-path tests failed with google-genai 2.25.0's
"only supported in Gemini Enterprise Agent Platform mode" for `generate_images`; the
no-image → Manim test passed before too (kept as a guard). Request body asserted:
`responseModalities ["IMAGE"]`, `imageConfig.aspectRatio 16:9`, prompt text; a 503 then success
= 2 requests and 1 ledger entry. Reviewer subagent (first attempt cut off by a usage limit, rerun): no Critical; it ran five
response shapes (text+image, WebP, blocked prompt, IMAGE_SAFETY, thought image) through the real
SDK. Its Warning (the Veo name isn't live-checked) → opt-in `live_veo` test + NEEDS_PIETRO; its
suggestions applied (thought filter proven by a test that fails without it, price per size,
imageSize/model URL asserted). Fakes in older tests lacked the SDK's `thought` field; fixed
there, not in the code. `make check`: 59 passed.
Not verified: the retirement dates, the new model names and prices (secondary sources; Google's
pages unreachable here). P0-3's live run checks the image model; the Veo name needs the opt-in test.
ASSUMED — `gemini-3.1-flash-image` (not `-preview`) is the GA name Google's deprecation table
maps Imagen 4 to; 1K images are sharp enough for a 10% slow drift at 1080p.
DIVERGED — none from DECISIONS (D3 is restored, not changed). CLAUDE.md still says "Imagen" in
its flow line and file table; left for Pietro since it's his instruction file.
NEXT — P0-7 (Veo daily cap from the ledger).

## 2026-09-27 P0-7 Enforce "Veo: max 2 clips per day" in code
CHANGED — `config.VEO_MAX_PER_DAY` (2). `ledger.veo_clips_today()` counts today's (UTC) Veo
entries (the only ones billed in seconds). `agents/ai_video.py`: `DailyCapReached` raised before
the budget check (a cached clip is still served); a start POST failing with 5xx/timeout is now
recorded as "may have started". `pipeline.py`: "Veo daily cap reached …; using a still" log
line; `--estimate` prices only the clips still allowed today and prints how many are left.
New `tests/test_veo_cap.py` (4); one P0-4 test updated (see DIVERGED). README, D10 note.
CHECKED — verified: red first (cap test got kind 'ai'; estimate priced 3 clips instead of 1;
the yesterday test passed before too, now also proves image entries don't count). Mutation:
without the start-failure record, the Veo start test fails. Reviewer subagent: no Critical;
its Warning (a started-but-unanswered job escaped the cap) fixed; suggestions applied.
`make check`: 63 passed.
ASSUMED — Past the cap a Veo scene should become a still (not stop the run), per the task text.
DIVERGED — P0-4's test asserted "no ledger entry" after a 503 on the Veo start; it now expects
one "may have started" entry. Deliberate: over-counting only makes the budget and cap stricter,
and D10 already treats a lost job as billed.
NEXT — P1-1 (automated QA report). All P0 tasks are done except P0-3 (blocked on keys).

## 2026-09-27 P1-1 Automated video QA report
CHANGED — New `qa.py` (`python qa.py build/<slug>/<film>.mp4` → `qa.json`, exit 1 on failure):
duration vs the script's estimate (words at WORDS_PER_MIN + scene pads − crossfades, ±30%),
scene count (manifest vs script), integrated loudness (±1 LU of −16), true peak (≤ −1 dBTP), ducking depth (≥ 6 dB), black
segments outside the opening/closing fades, narration inside any crossfade. `pipeline.main`
runs it after rendering and exits 1 if it fails. `config.py`: QA_* thresholds, FADE_IN_S /
FADE_OUT_S, MASTER_TP_DBTP −2.0 (was −1.5), LEAD_IN_S 0.6→1.4 and TAIL_S 1.8→1.4 with asserts
(crossfade inside silence both sides; ≥ 1.2 s between narrations) (D14). `assembly.py`: one
shared `mix_graph()` (+ `music_graph`, `duck_graph`, `mix_key`) used by `add_music` and qa.py;
the mix graph gained a `[voice]volume=1.0` stage, so existing films re-mix once (FFmpeg only).
New `tests/test_qa.py` (13); `tests/test_live.py` checks QA; `tests/test_assembly.py` derives its onset search from
config. README "Quality check", D14, D15, NEEDS_PIETRO (pacing FYI).
CHECKED — verified: a healthy 6-scene test film (real assembly code, 320×180, one scene on
the dark Manim background) passes all 7 checks: 39.2 s vs 38.8 s estimate, −16.3 LUFS,
−11.1 dBTP, ducking 10.8 dB in the film (D2's hand measurement ~10 dB), no stray black, silent
crossfades. Faults, each failing its own check: film turned down 8 dB after mixing → loudness
only; voice at −34 LUFS (under the sidechain's absolute threshold) → ducking; film mixed with
DUCK_RATIO 1 → ducking (stale stamp) and, with QA on the same settings, ducking measured ~0;
mix wired to the raw bed → ducking; lead-in 0.6 s → narration_in_crossfade + ducking (no
pause long enough); black scene → black_frames; script 3× longer → duration; ~0 dBFS tone →
true_peak; CLI exit codes; pipeline exits 1 on a failed report. Master true peak on bursty
pink noise: −1.2 dBTP at TP −1.5, −1.8 at −2.0. Reviewer subagent: first pass Critical — my
first ducking check measured the settings, not the film (films with no ducking passed at
10.5 dB); fixed and re-reviewed: no Critical (its probes: stale → fail, mis-wired → 0.2 dB).
It also found the pix_th 0.10 false positive on our own background (verified; now 0.05).
`make check`: 76 passed (3 min 27 s; the QA tests build nine small films).
ASSUMED — ±30% for the duration check (voice speed is unknown before TTS). The new lead-in
and tail values (1.4 / 1.4 s) are a pacing choice, flagged in NEEDS_PIETRO.
DIVERGED — D5's rule extended by D14 (evidence in D14); LEAD_IN_S/TAIL_S changed. (An earlier
draft of this entry claimed a with/without-sidechain comparison was equivalent to "speech vs
pauses"; the reviewer showed it measured config, not the film. The shipped check measures the
film, speech vs pauses, as the acceptance says.)
NEXT — P1-2 (vision review of stills). Risks: `make check` is getting slow (~3.5 min); the
ducking margin (4.8 dB) is untested on real music — confirm on the first live run.

## 2026-09-27 P1-2 Visual review of stills
CHANGED — New `agents/still_critic.py` (Claude vision verdict `{ok, problems}` on a JPEG
preview + the scene's concept and description). `agents/image_agent.py`: `reviewed_still`
(generate → review → regenerate with a "what to show" prompt plus earlier problems,
STILL_REVIEW_RETRIES=2 → `StillRejected`), per-scene `review_<key>.json` written after every
attempt, `is_decided`. `agents/llm.py`: `structured(images=...)` with a text + fixed per-image
token estimate; a tool call cut off at max_tokens raises. `utils.preview_jpeg` (long edge ≤
PREVIEW_PX). `pipeline.py`: `make_visual` uses the review ("still failed review …; falling back
to Manim"); manifest links each scene's review; `--estimate` prices undecided stills (image +
review), rejected ones as Manim, and a worst case with every retry plus Manim. `config.py`:
STILL_REVIEW_RETRIES, STILL_REVIEW_MAX_TOKENS, PREVIEW_PX, EST_IMAGE_TOKENS,
EST_STILL_REVIEW_TOKENS. Tests: `tests/test_still_review.py` (12); conftest `stills_approved`
for tests not about the review; the paid-call guard is now a BaseException so the fallbacks'
`except Exception` can't hide it. README, D16.
CHECKED — verified: red first (7 of 8 original tests failed: no review happened). Reviewer
subagent: no Critical; its warnings fixed with tests that fail without the fix (mutations):
concept not in the review key; base64 counted as text (a real 1376×768 preview is >20k base64
chars; estimates for tiny and real images now equal and < €0.02); log saved only at the end
(a crash re-reviewed attempt 1 and accepted the rejected image); guard as AssertionError
(swallowed into Manim). `--estimate` for rejected / accepted-but-missing / accepted states
tested. `make check`: 88 passed (3 min 22 s).
ASSUMED — 2 retries then Manim (from the task text); the reviewer's standard ("artistic
simplification is fine when it doesn't teach something wrong").
DIVERGED — test_budget's estimate fixture now marks scene 2 as decided with an accepted still
on disk (a bare still file no longer means "nothing to buy": its review would still be owed).
NEXT — P1-3 (Manim timing fit). Not verified live: how strict the reviewer is on real images
(too strict → many Manim fallbacks and extra spend; watch the review logs on the first run).

## 2026-09-27 P1-3 Manim timing fit
CHANGED — `agents/manim_agent.py`: `_fit_timing` runs after a successful render (outside the
error-fix loop): if the render is more than `MANIM_MAX_SHORTFALL` (25%) shorter than its scene,
Claude is asked once to retime it (measured and target lengths given, "not longer"); the render
with the smaller timing error is kept, an overshoot counting double (the assembler cuts the end
off). Fail-soft: any problem while retiming keeps the original; only BudgetExceeded stops the
run. `config.MANIM_MAX_SHORTFALL`. `--estimate` worst case counts the retime call. New
`tests/test_manim_timing.py` (7); a cache test isolates itself from retiming; two estimate
expectations include the retime.
CHECKED — verified: red first (a 4.0 s render for a 10 s scene stayed 4.0 s; Claude asked once
instead of twice). Now measured before 4.0 s → after 9.5 s (mocked renderer whose clip length
comes from the code). Retime that fails, is shorter (3 s) or overshoots (15 s) keeps the
original; exactly one extra Claude call. Reviewer subagent: no Critical; its warnings fixed
(retime inside the render try could discard a good render and trigger a fix round; estimate
missed the call). Mutations caught: symmetric timing error; a retiming error inside the render
try. `make check`: 95 passed (3 min 21 s).
ASSUMED — Overshoot counts double; renders cached before this change are not retimed (the
threshold isn't in the cache key, which is fine: only new renders are affected).
DIVERGED — none.
NEXT — P1-4 (YouTube metadata + SRT). Not verified live: whether Claude's retimes land close
to the target on real Manim code.

## 2026-09-27 P1-4 YouTube metadata
CHANGED — New `metadata.py`: `write_metadata(work)` → `metadata.json` (title, description =
`YOUTUBE_DESCRIPTION` + chapter list, chapters, duration) and `subtitles.srt`. Chapter starts are
each chapter's first scene start in the film (the crossfade arithmetic over the clips' video
lengths); chapters under 10 s merge (a short opening keeps 00:00 and takes the next title,
others go to the chapter before, the last is measured to the film's end); fewer than 3 →
no list in the description. SRT: each scene's narration spans its measured audio after the
lead-in, split into cues of whole sentences (≤ 84 chars, two lines near 42) timed by length.
YouTube limits: `<`/`>` removed, title clipped to 100 chars, description > 5,000 bytes refused.
`pipeline.main` writes it after rendering. The test film builder moved to `tests/conftest.py`
(`build_film`, with narrations/chapters; `small` fixture). README, `config.YOUTUBE_DESCRIPTION`,
NEEDS_PIETRO (FYI on the description text).
CHECKED — verified: chapter starts and each scene's first/last cue match voice onsets/ends
measured in the decoded narrated.mp4 (±30 ms / ±80 ms incl. mp3 padding); chapter rules unit-
tested (short opening / middle / last / all short); hour timestamps; cue packing (no flash
cues from "Dr." or "…"); YouTube limits. Reviewer subagent: no Critical; it measured onsets
itself (all first cues within 10 ms of the voice, in narrated.mp4 and the final film). Its
warnings fixed (tests re-derived the code's arithmetic → now measure the film; merge cases
untested → unit tests; YouTube limits). Mutations caught: subtitles ignoring the lead-in; wrong
crossfade arithmetic (a "container duration" mutant was equivalent: container = video length
since P0-5). `make check`: 106 passed (3 min 49 s; metadata tests now build one film).
ASSUMED — The title comes from script.json (what you'd edit), chapter titles from outline.json.
The description opening line is a placeholder (NEEDS_PIETRO).
DIVERGED — none.
NEXT — P1-5 (parallel TTS and image generation, with budget reservation under a lock).

## 2026-09-27 P1-5 Parallel generation
CHANGED — `pipeline.py`: `generate_assets` (narration for all scenes, then visuals) on
`config.WORKERS` (4) threads via `in_parallel` (ordered results; the first failure cancels what
hasn't started, sets `ledger.stopping` until in-flight calls finish, then clears it); clips are
still built sequentially. `ledger.py`: `reserve()` holds each call's estimated cost under an
RLock (spent + held + this ≤ budget) until the call has recorded; reads under the lock;
`stopping` / `interrupted` events. `utils.py`: `output_lock` per output (two scenes with the
same cache key pay once), unique temp names, atomic `save_json`, `log()` single-write lines.
Voice / image / Veo / Manim / Claude call sites: lock → re-check cache → reserve → buy. Veo jobs
run one at a time (daily cap can't be raced) and are abandoned only on Ctrl-C. Threaded
messages carry the scene id. New `tests/test_parallel.py` (9); conftest resets the stop events
and holds per test; test_cache fakes name files by hash (thread-safe). README, D17.
CHECKED — verified: red first: 8 concurrent narrations with budget for 3 bought 8 (now 3);
duplicate line/picture across scenes bought 4× (now 1×); a failure let 20/20 items start (now
< 6); no refusal after a stop. Wall-clock, 8 scenes with 0.2 s fake latency per TTS and image
call (seeded jitter): ~3.5 s sequential → ~1.35 s on 4 workers (3 runs: 3.52/1.29, 3.87/1.35,
3.45/1.41); the ceiling below 4× is each wave waiting for its slowest call plus ~0.3 s of
sequential local work. Reviewer subagent: first pass 1 Critical (duplicate keys paid twice and
crashed on the shared temp file — I had flagged it) + 3 warnings; fixed and re-reviewed (its
repros: 60 → 30 paid calls, 20 → 5 started); second pass 2 warnings (stop flag leaked across runs;
a budget stop abandoned a paid Veo job) fixed, each with a test that fails without the fix.
`make check`: 115 passed (3 min 51 s).
ASSUMED — 4 workers; clip rendering stays sequential (FFmpeg is already multi-threaded).
DIVERGED — D10's "check-then-call is not atomic" limit is now closed within one process (D17);
two processes sharing the ledger still aren't coordinated.
NEXT — P1-6 (faster still rendering). Risk: Manim renders may now run 4 at a time (CPU heavy).

## 2026-09-27 P1-6 Faster still rendering
CHANGED — `assembly.py`: `clip_encoder(kind)`: still and Manim scene clips are encoded with
`config.CLIP_X264` (x264 veryfast crf 14); Veo clips and the film keep `FILM_X264` (medium crf 18,
as before); `_still_filter` takes its upscale from `config.KEN_BURNS_UPSCALE` (3, unchanged).
New `scripts/bench_stills.py`: the benchmark every D18 number comes from (times the real
`build_scene_clip` / `crossfade_concat`; SSIM against lossless renders; motion per frame;
`--compare IMAGE` renders the drifts to watch). `tests/test_assembly.py`: which encoder each clip
kind and the film get, and that the upscale comes from config. D18 written; README render times;
numpy in requirements-dev (the benchmark); BACKLOG P1-9, P1-10 (`[~]`), P2-5; NEEDS_PIETRO: look at
the drift.
CHECKED — verified with the benchmark (D18, one run, 4 cores, 20 s scenes): still clip step
15.06 → 8.42 s (pan), 18.01 → 9.31 s (push-in), −44% / −48% (43–49% in all five runs made);
film SSIM −0.00007 / −0.00034; motion unchanged (jitter 0.685 → 0.683, 0.470 → 0.465 px); Manim
clip −13%, SSIM −0.00003. NOT met end to end: a still scene including the film's encode is
−26% / −24% (P1-9). Go/no-go gates fixed before the last runs (clip ≥ −40%, film SSIM within
0.0005, jitter within 0.01 px) passed. The test fails when every kind gets the fast encoder and
when the upscale is hard-coded (both mutations run). `--compare` run: 2 min 10 s. Reviewer:
pass 1, one Critical (D18's numbers could not be reproduced from the script) plus warnings; while
fixing it I found three mistakes of my own, each diagnosed before changing anything: unseeded test
sources (numbers moved between runs; seeds now fixed and checked by hash), a shift estimator pulled
to whole pixels (0.06 px error; the phase-slope one is off by ≤ 0.0022 px), and a push-in jitter
measure that mixed speeds (0.54 → 0.65 for identical motion; now 240 px strips). Pass 2: no
Critical; 5 warnings, all fixed (the stop-go is on even pixels because zoompan runs in yuv420p —
checked with showinfo — and the yuv444p variant it suggested is now measured; step statistics
printed by the script; 3 repeats and the observed ±8% timing spread stated; scope of the tick;
film/clip ratio) and 4 suggestions taken. Those fixes were checked by me against the benchmark
output, not re-reviewed. `make check`: 116 passed (4 min 1 s) on the committed state.
ASSUMED — "still-scene render time" in the criterion means the still's clip step (the README had
named the drift as the heaviest step); by that reading ≥40% is met, end to end it isn't.
"Without visible jitter": the motion is unchanged; whether the drift's existing stop-go is visible
is not verified (P1-10, needs Pietro). Veo clips keep the old encoder (grain: −0.0067 SSIM).
DIVERGED — nothing in DECISIONS reversed (no entry fixed the encoder). From my own earlier output:
`_still_filter`'s docstring claim that 3× keeps zoompan's positioning "from producing visible
jitter" is only partly true (D18); reworded. From my own gate: the push-in jitter gate I set first
failed (0.540 → 0.649) on a 480 px strip; I diagnosed the instrument (identical motion in narrow
strips), replaced it, and re-measured everything with the replacement.
NEXT — P1-7 (don't re-attempt failed paid generations). Risk: none known from P1-6; existing
builds re-render their clips once (free), and old clips stay on disk until P2-5.

## 2026-09-27 P1-7 Don't re-attempt failed paid generations
CHANGED — new `failures.py`: `Failures` (per film `build/<slug>/failures.json`: what, scene,
error, time, by the generation's cache key), `FailedEarlier`, `lasting()` (which errors are worth
remembering). `ai_video.render_scene` and `image_agent.render_still` check it before paying,
record a lasting failure, clear the entry on success. `pipeline.py`: `make_visual` passes it and
falls back on `FailedEarlier`; `generate_assets` / `render_film` take `retry_failed`; CLI
`--retry-failed`; `--estimate` counts the fallback for failed scenes (`image_agent.next_still`
finds the next review attempt's file). `utils.py`: `CommandFailed` (FFmpeg/Manim errors, a
RuntimeError subclass), `redact()`, applied in `log()`. README, D19. New `tests/test_failures.py`
(18).
CHECKED — verified: red first (no module; the estimate counted €2.94 for a Veo clip that would
not be bought). The mocked second run makes no provider call for a failed Veo scene, a failed
still, or a failure on a later review attempt; `--retry-failed` asks again and a success clears
the entry; budget stop, daily cap, Ctrl-C, a network error and a full disk are not recorded;
two scenes sharing a failed key ask once even when retrying; 32 concurrent records all kept; no
key in failures.json or the output. 16 mutants, each killed (the lock one 5 of 5 times; the
concurrent test passes 10 of 10 with the lock). Reviewer: no Critical; 4 warnings, all fixed
— the main one showed my D19 claim false (I wrote transient errors "cannot be told apart", but
`retries.is_transient` does exactly that; they were being recorded, so a network blip would have
pushed a film's remaining scenes to Manim for good) — plus the retry double-pay, 5 untested
behaviours, and unredacted log lines; 3 suggestions taken. Fixes checked by the mutants, not
re-reviewed. `make check`: 134 passed (3 min 48 s).
ASSUMED — a failure is kept until `--retry-failed` (no expiry); a changed timeout or key doesn't
clear it (README says to use `--retry-failed`). A still rejected for good by Claude stays P1-2's
decision; `--retry-failed` doesn't reopen it (delete its `review_*.json` to).
DIVERGED — none from DECISIONS.
NEXT — P1-8 (the closing fade dims the last narration).

## 2026-09-29 P1-12 Veo 4 as a substitute for Veo 3 (Pietro's request)
CHANGED — `config.py`: `VEO_RESOLUTION` (the film's 1080p, asserted 720p/1080p);
`VEO_USD_PER_SECOND` per model and resolution (Veo 3.1 and Veo 3.1 Lite) plus
`VEO_USD_PER_SECOND_UNLISTED`; `VEO_MODEL` stays `veo-3.1-generate-preview`. `ai_video.py`:
sends `resolution` (never `generate_audio`); resolution is in the clip's cache key.
`ledger.video_eur` prices by model and resolution. New `tests/test_veo_model.py` (4);
`test_budget.py` pinned to a listed model and freed from the "a clip costs over €1" premise;
the live Veo check also asserts the clip's height. D20; README, PLAN, NEEDS_PIETRO (a new
decision: Veo 3.1 or Lite), `.env.example`.
CHECKED — verified: no "Veo 4"/"veo-4" string in google-genai 2.25.0, the latest release
(PyPI JSON, fetched today); the SDK's Gemini-API path sends `resolution` and raises on
`generate_audio`; its tests name `veo-3.1-generate-preview` and `veo-3.1-lite-generate-preview`
"latest" in different files. What goes over the wire, checked through the real SDK on a mock
transport: model path, `resolution`, `aspectRatio`, no `generateAudio`. `--estimate` for a
15-min film: Veo 3.1 €8.85 / worst €15.16; Lite €4.14 / €10.45. 6 mutants killed. Not verified:
Veo 4's absence beyond the SDK and secondary sources (Google's pages and Wikipedia are blocked
here); all prices (secondary sources); whether the API accepts Lite at 1080p (only a live run
can show). Reviewer: no Critical; its main warning reversed my first version, which had
switched the default to Lite; see DIVERGED. Also fixed: wording that called unverified things
verified; the plan's budget warning, which I had dropped although the worst case is still
over €10; an unlisted `VEO_MODEL` in `.env` could break a test; a film height other than
720/1080 would have made every Veo scene quietly fail. `make check`: 138 passed.
ASSUMED — "substitute for Veo 3" meant something newer and at least as good. Nothing like that
exists, so the default is unchanged.
DIVERGED — my first version made Lite (the cheapest tier, never seen) the default, which is a
taste and money call CLAUDE.md reserves for Pietro; reverted to Veo 3.1, with the choice in
NEEDS_PIETRO. D13's Veo settings are updated by D20 (resolution now sent explicitly).
NEXT — P1-8 (the closing fade dims the last narration).

## 2026-09-29 P1-8 The closing fade dims the last narration
CHANGED — `assembly.mix_graph`: the closing `afade=t=out` moved from after `amix` (where it
faded voice and music together) onto the ducked music branch, so only the bed fades. New
`tests/test_closing_fade.py`: a narrow band-pass per scene pitch hears one narration alone in
the finished film. BACKLOG: P1-8 ticked; new P2-6 (each narration's first second is louder)
and P2-7 (the picture starts fading before the last word); P2-4 moved last. PLAN phase 1 list.
CHECKED — verified: before the fix, the last narration faded ~13 dB by its last word (band
levels in the film); the test fails on the old mix (whole narration −3.5 dB against the one
before) and passes on the fix (reviewer measured +0.08 dB whole, −0.02 dB last second; music
at the film's end 30.5 dB below the pause before). QA tests pass unchanged (the music-only
render is the same; the fade windows stay excluded). `make check`: 139 passed. Two mistakes of
my own while writing the test, each diagnosed from data before changing it: (1) a "within 20 dB
of the peak" start caught another scene's click, misplacing the windows (now 6 dB); (2)
comparing the last narration's end with its own start still showed 1.7 dB after the fix.
Measured on the voice-only track, that 1.7 dB is in every narration before any mixing: the
per-scene single-pass loudnorm plays the first second louder, then holds (P2-6). So the test
compares with the narration before, as the criterion says. The reviewer suggested finding a
narration's end from its level, which weakened the test on the old mix (−2.3 dB instead of
−3.5, because a fade pulls a level-based end earlier). I used the narration file's own length
instead. Reviewer: no Critical, no Warning; 4 suggestions taken, one of them in that changed form.
ASSUMED — none.
DIVERGED — none.
NEXT — P1-9 (faster final film encode).

## 2026-09-29 P1-13 ElevenLabs Eleven v4 as a substitute (Pietro: "ElevenLabs Veo 4")
CHANGED — `config.py`: `TTS_MODEL` overridable from `.env` (default `eleven_multilingual_v2`);
`TTS_SETTINGS_ACCEPTED` (v4 and v4 turbo: stability, similarity_boost); `TTS_USD_PER_1K_CHARS`
per model, with the unlisted price the priciest listed. `agents/voice.py`: `voice_settings()`
sends a model only the settings it takes, and the cache key hashes what's sent.
`ledger.tts_eur` prices by model. New `tests/test_voice_model.py` (5). The opt-in paid checks
(one Veo clip; the new four-way voice A/B) moved to `tests/test_live_optin.py`. New offline
`tests/test_live_selection.py` reads the Makefile's smoke recipe and checks what it selects.
D21; D20 and its NEEDS_PIETRO entry note that I misread "Veo 4"; a new NEEDS_PIETRO entry (v4:
listen first); README, `.env.example`, PLAN, `pyproject.toml` markers, conftest's offline guard.
CHECKED — verified: the default model's request body and cache key are byte-identical to
before (the test compares against the P0-1 key formula; reviewer checked against HEAD), so no
paid narration is bought again; v4 is sent stability and similarity only; 6 mutants killed.
`make smoke`'s selection: 5 smoke tests. Before, it was 7, including the Veo clip and the voice
A/B. The selection test fails when a module-wide `live` mark is put back. `make check`: 146
passed. Not verified: every fact about v4 (reported by secondary sources that agree;
elevenlabs.io is blocked here and ElevenLabs' SDK 2.70.0 doesn't name v4): the model IDs, no
speed setting, the price. Reviewer: 1 Critical, which predates this task: `make smoke` ran the
"opt-in" Veo clip (~€3) because test_live.py marks its whole module `live`. I had added that
test in P0-7, and my NEEDS_PIETRO note said it wasn't in `make smoke`; a dated correction is
there now. Fixed by moving the opt-in checks, and confirmed by a re-review. Also fixed:
unverified v4 claims stated as fact outside D21; `BUDGET_EUR` left lowered after the live
tests; an outage past the retries would have been reported as a refusal. Suggestions taken:
a v4-with-speed variant in the A/B, parsing every command of the smoke recipe, and checking
pytest's exit code.
ASSUMED — "ElevenLabs Veo 4" = Eleven v4 (the only "4" at ElevenLabs; its video product offers
Veo up to 3.1). The default stays until Pietro has listened (taste, CLAUDE.md).
DIVERGED — none from DECISIONS. My misreading of the earlier request (P1-12) is recorded in
D20 and NEEDS_PIETRO rather than undone: that work stands as a check of the Veo options.
NEXT — P1-9 (faster final film encode).

## 2026-09-30 Repository moved to `Beastro12/edu_video` (Pietro's request)
CHANGED — edu_video now lives in its own repository, `Beastro12/edu_video` (private), with `main`
as the working branch. It was developed inside the meal-planner repo `Beastro12/Mise`, in
`edu_video/`, on branch `claude/new-project-setup-b6eeid` (see the P0-1 entry). Pietro wants the
two projects completely separate. The history was carried over with `git subtree split
--prefix=edu_video`: all 19 commits, and the tree is identical to that folder at `e030798` (now
`aae90aa`). The Mise PR (#3) was closed unmerged; nothing from edu_video was ever in Mise's `main`.
DIVERGED — the P0-1 note on where commits go no longer applies. From now on, commit and push in
this repository only. Nothing goes to `Beastro12/Mise` or its old branch.
NEXT — unchanged: P1-9 (faster final film encode).

## 2026-09-30 P1-9 Faster final film encode (blocked: Pietro's trade-off)
CHANGED — No change to how films are encoded: `FILM_X264` stays medium crf 18 (D22). Veo clips
now have their own encoder setting, `VEO_CLIP_X264` (medium crf 18, as before), so that a
faster `FILM_X264` can't also push Veo footage through two fast encodes (`assembly.clip_encoder`;
same arguments, so cache keys are unchanged). `scripts/bench_stills.py`: `--film [KIND ...]`,
`--repeats N`, `--tunes`, `--encoders preset:crf[:tune],...`, x264 `tune`; clips for the grid are
built once, without a film encode. Tests: the Veo clip's encoder, and a new test that changing
`FILM_X264` leaves it alone. D22; BACKLOG P1-9 `[~]`; NEEDS_PIETRO: the trade-off; PLAN.
CHECKED — measured on a 20 s scene of each kind (D22 lists the runs and baselines): 14 x264
settings, with gates fixed before the data (≥40% faster film encode on stills; SSIM within 0.0005
for pan, push-in, Manim and Veo; size ≤ +25%). None passes all three. veryfast crf 15.5 passes
for stills and on Manim's quality and size, but Veo scenes lose 0.007 SSIM. veryfast crf 13 keeps
quality everywhere, but still files grow 32–68%. The new test fails if Veo clips follow
`FILM_X264` (mutant run). `make check`: 147 passed. Reviewer: first pass, 1 Critical. My
NEEDS_PIETRO note said trying a faster film encode is "one line", but that line also changed
the Veo clip encoder, so the Veo figures wouldn't have held. Fixed by the separate setting, and a
re-review confirmed it. Also fixed: an overstated per-second encode cost and time saving;
wording that says which runs and baselines each figure comes from; the benchmark's argument
parsing. At the reviewer's suggestion I measured crf 15.5, now the best option for Pietro.
Not verified: whether −0.007 SSIM on grainy footage is visible; how file sizes grow on real stills.
ASSUMED — none.
DIVERGED — the main grid run was stopped by the tool's 10-minute limit after 3 Veo rows; the
rest were measured in separate runs (SSIM and size repeat exactly; times are compared within
each run).
NEXT — P1-11 (pin dependency versions).

## 2026-10-14 P3-1 Research brief for a film (`--brief FILE`)
CHANGED — Pietro's first film topic rests on a July 2026 paper, so the script agents need a brief
of verified facts (D23):
- `pipeline.py`:
  - `--brief FILE` (read as utf-8-sig; a missing or empty file is a usage error).
  - `get_script` passes the brief to the outline agent, the writer and the critic.
  - `_stamp_brief` writes `build/<slug>/brief.key` (the brief's content key, or `none`) before
    any generation. It refuses a different brief, or a missing one, once a script file exists.
  - `keep_brief` copies the brief to `build/<slug>/brief.md` after the script stage.
  - The estimate counts the brief wrapper on every script call, plus `critic.BRIEF_CHECK` on
    reviews.
- `agents/script_agent.py`: `brief_block` opens the user prompt. The system prompts are
  unchanged.
- `agents/critic.py`: `BRIEF_CHECK`.
- `metadata.py`: `brief_sources` adds the brief's `## Sources` to the YouTube description, only
  when its stamp matches. It handles wrapped entries, `#`/`##` ends, `###` headings, comments
  and list markers.
- `utils.brief_key`; `config.BRIEF_FILE` and `BRIEF_KEY_FILE`.
- README run line; BACKLOG: new P3 section; D23.
- Tests: `tests/test_brief.py` (59 tests, 0.4 s).

CHECKED:
- `make check`: 206 passed, ruff clean.
- Without a brief, every prompt is byte-identical to HEAD. The reviewer compared system prompt,
  user prompt, schema and max_tokens in 11 cases, and a test pins the old prompt strings.
- The implementer confirmed by mutation that the tests catch: a removed refusal, a removed
  stamp write, a critic check moved after the scenes, a brief dropped from the estimate, and a
  disabled stamp check in metadata.
- Reviewer, first pass: 1 Critical. A changed brief silently reused a script written from
  another brief, or none, while the description cited the new brief's Sources. Fixed with the
  stamp and refusal.
- Also fixed from the first pass: the Sources parser on wrapped and nested markdown; an 18 s
  film fixture replaced by stubs; exact-equality prompt asserts; a byte-order mark; names in
  config.
- A stale `brief.md` from an abandoned run no longer reaches the description.
- Second pass: no Critical.

ASSUMED — Pietro writes the brief, or Claude Code does, from sources he can check. The pipeline
doesn't verify facts itself.

DIVERGED — none from DECISIONS (D23 is new). The work was implemented by a Sonnet subagent and
reviewed by me plus an independent reviewer subagent (the operating model Pietro asked for).

NEXT:
- P3-3 (this film's brief and script), which also takes the second review's two warnings:
  - Reruns must repeat the exact `--brief`. Use the kept copy when the stamp matches.
  - `--estimate` doesn't say a run would be refused.
- Then P3-2 (style presets).

## 2026-10-14 P3-3 The film's brief and script (`topics/ai-global-workspace/`)
CHANGED:
- `topics/ai-global-workspace/`:
  - `brief.md`: the research brief. Every fact is labelled [A] (verified in Anthropic's own
    post) or [B] (established science, general terms only). It has binding hedging rules and
    Sources limited to the works the film draws on.
  - `outline.json` and `chapter_01–05.json`: 39 scenes, 1,929 words. That is about 16 min of
    narration, or 16 to 18 min with pauses.
  - `script.md`: reading form, a provenance header, and a fact table mapping each scene to its
    brief lines.
  - `brief.key`: the brief version the chapters were reviewed with.
  - Title: "A Small Lit Stage: Global Workspace Theory and Language Models".
- `pipeline.py` (seeding):
  - A run with `--brief` copies in, file by file, the brief folder's outline and chapters that
    the build lacks.
  - It does so only when the build's outline is the folder's, and it stamps first.
  - It refuses when the folder's `brief.key` doesn't match its brief.
  - It names build files that differ from the folder's.
  - `--estimate` prices a seeded script without writing anything.
- Rerun fixes from P3-1's review:
  - A rerun without `--brief` uses the kept brief when its stamp matches.
  - The refusal message names its case and suggests the kept copy.
  - `--estimate` says when a run would be refused.
- `metadata.parse_sources` skips rules, fences and tables. `utils.kept_brief`.
- Tests:
  - `tests/test_brief.py`: seeding, interrupted seeds, deleted chapters, a stale topic stamp,
    estimates.
  - `tests/test_topics.py`: every topic folder's outline and scene rules, `brief.key`, and
    `script.md` equal to its JSON, chapter by chapter.
- README run notes; BACKLOG P3-4 (new).

CHECKED:
- **How the script was made:**
  - A Sonnet subagent wrote the outline and chapters with the pipeline's own prompts
    (`OUTLINE_SYSTEM`, `CHAPTER_SYSTEM`) and the brief.
  - A second subagent reviewed it following the critic's `SYSTEM` prompt and the brief.
  - **Critic's verdict:** no chapter approved on the first round; 21 issues, all applied. They
    included unattributed findings, no access/experience line for six minutes in chapter 3, a
    visual teaching a false separation, glosses, and a meta-reference.
- **My fact-check against the post** changed:
  - "holding" to the post's "on its mind";
  - "think about" to "concentrate on";
  - the blog title wrongly given as the paper's title;
  - "rival theories agreed" to their supporters;
  - a spider and ant still the still critic would reject;
  - the closing stage simile.
- **Reviewer, first pass: 1 Critical.** Seeding was all-or-nothing, so an interrupted seed or a
  deleted chapter made the writer replace reviewed scenes, as paid calls. Fixed by per-file
  seeding, with tests for both cases.
- **Reviewer content warnings, fixed:**
  - three [A] lines the saved post didn't support (relabelled or fixed);
  - Sources citing works the film doesn't use, and an unchecked paper title (removed);
  - an unlabelled provenance claim (now stated exactly).
- **Second pass: no Critical.** The reviewer compared `script.md` with the JSON in code (0
  mismatches) and checked every [A] line against the saved post.
- **CLI with no keys, in a temp copy:**
  - `--estimate` printed "would seed outline.json, chapter_01–05", €2.05 typical and €5.06
    worst case. Stills are counted as Manim without a Google key, so with one the figure
    differs. Nothing was written.
  - `--script-only` seeded 6 files and built 39 scenes, 1,929 words, with 0 Claude calls.
- `make check`: 265 passed before the final small fixes. After them, ruff is clean and
  test_topics, test_brief and test_script_flow pass (106). The full run happens before the
  commit.

ASSUMED:
- "Kurzgesagt style + others I said I like" means a Kurzgesagt-inspired look with
  SleepOnPhysics' calm voice and pacing (plan approved 2026-10-14).
- The film gets its own title, not the magazine's headline.
- The New Scientist article itself (paywalled, and blocked here) is not used. Only its question
  is.

DIVERGED:
- The script was written in-session by subagents following the pipeline's prompts, not by a
  pipeline run (no keys here). `script.md` says so.
- It runs 1.1 min of narration over the planned 15 min; still within 10–20 min.

NEXT:
- P3-2 (style presets).
- Not verified: the paper's own title and address (blocked here); what the outside
  commentaries say (not used).

## 2026-10-14 P1-11 Pin dependency versions
CHANGED:
- `requirements.lock` (new): 68 exact pins from `pip freeze --exclude-editable` of the tested
  venv. Its header gives how it was made, how to install and how to regenerate (only on Linux /
  Python 3.11).
- `tests/test_lock.py` (new, 16 tests): the lock is exact `name==version` lines; it satisfies
  the ranges in both requirements files; installed versions equal the pins. Failures name the
  packages and the fix.
- README and KICKOFF install from the lock with `python3.11 -m venv`.
- `requirements-dev.txt` declares `packaging` (the test imports it).
- NEEDS_PIETRO: the CI entry now installs the lock, plus an FYI to reinstall once.
- D24.

CHECKED:
- A fresh venv from the lock installed with no extra packages (its freeze equals the lock) and
  passed `make check` (265 passed), as verified by both the implementer and the reviewer.
- The lock is byte-identical to the working venv's freeze.
- Mutation checks: a changed pin, a raised range, a missing package and a `-e` line each fail
  the tests.
- Reviewer, first pass: 1 Critical. KICKOFF.md still installed from the ranges, and those
  resolve 19 newer versions today, so following it would fail the new test. Fixed.
- Also fixed:
  - the lock is for Python 3.11 (said in README and KICKOFF);
  - a regeneration trap on macOS (the lock header now says Linux only);
  - the CI note in NEEDS_PIETRO;
  - `packaging` declared.

ASSUMED — Pietro's Mac runs Python 3.11 or can install it. The macOS wheel facts come from PyPI
listings, not an install.

DIVERGED — none (D24 is new).

NEXT — P3-2 (style presets).

## 2026-10-14 P3-2 Visual style presets (`--style calm|flat`)
CHANGED:
- `config.STYLES` (`calm` and `flat`): still and Veo prompt suffixes, Manim style lines and
  background. `config.STYLE` comes from `VISUAL_STYLE` (default `calm`).
- `image_agent.style()`, `ai_video.style()` and `manim_agent.system()` read the active preset at
  call time. `assembly.pad_colour()` likewise.
- `pipeline.py`:
  - `--style`, resolved as flag > the build's record (`build/<slug>/style`) > default, and
    printed on every run and estimate.
  - The record is written before the script stage (not on a refused run).
  - An explicit switch is announced.
  - `manifest.json` has `style`.
- `tests/conftest.py` pins `calm` for offline tests.
- `tests/test_style.py` (52 cases); the exact rerun output in `test_brief.py` gained the style
  line.
- README run line; `.env.example`; D25; NEEDS_PIETRO (the look); BACKLOG note on P2-5.

CHECKED:
- `calm` is byte-identical to HEAD. The reviewer ran HEAD's modules against the new ones:
  - on all 39 scenes of the first film plus 3 synthetic ones: every still, review and Veo cache
    path, retry prompt and prompt actually sent;
  - Manim system prompt and paths, for both LaTeX settings: 0 of 640 differ;
  - scene clips: 20 of 20 names equal.
  Under `flat`, all of them differ, so there is no cross-style reuse. Review and failure keys are
  style-keyed too.
- The flat background `#162044` (luma 32.5 vs 19.3) passes the real `qa.black_segments`.
- The full suite passes with `VISUAL_STYLE=flat` in the environment.
- Implementer mutation checks: 20 breaks caught in total.
- My two fixes after the second review, each confirmed by mutation:
  - the record is now written before the script stage;
  - a refused run records nothing.
- Reviewer:
  - first pass, no Critical. W1: a rerun without `--style` quietly reverted to calm and bought
    every picture again. Fixed by the build's record.
  - second pass, no Critical. Two warnings: `make check` depended on `.env`; a run stopped in
    the script stage forgot its style. Both fixed.

ASSUMED — the reading of "kurzgesagt style + others I said I like" (D25, NEEDS_PIETRO). A
pre-P3-2 build with pictures but no record counts as unrecorded; none exists, since no live run
has happened.

DIVERGED — none (D25 is new; calm is unchanged).

NEXT — P2-3 (run report), then P2-7 and P2-6 (two defects in every film), then P2-2 (thumbnail).

## 2026-10-14 P2-3 A `run_report.md` per film
CHANGED:
- `run_report.py` (new): every run past argument parsing writes `build/<slug>/run_report.md` in
  a `finally`, including a stopped run and `--script-only`; never `--estimate`. It covers the
  outcome, flags, style, brief, models, costs, stage timings, scenes with fallbacks and their
  recorded reasons, QA check by check, and next steps. The previous report is kept as
  `run_report.prev.md`.
- `ledger.py`: `attribute_to(film)` adds `film` and `run` to entries made during a run;
  `entries(**match)`.
- `pipeline.py`: seven stage marks and the `recording` block in `main`. `sys.exit(1)` on a QA
  failure moved outside the block.
- Tests: `tests/test_run_report.py` (46); two exact-output expectations in `test_brief.py` (the
  new console line, and the report in a crashed build's listing).
- D26; BACKLOG P2-3 acceptance written down, plus P1-14 (new).

CHECKED:
- Implementer mutation checks: 21 mutants, all killed. These cover attribution, run-vs-film
  costs, stale manifests, three redaction layers, stage marks, writing on failure, `sys.exit`
  placement, write failures masking errors, the previous-report move, Ctrl-C advice, a gone
  console, and QA shape via the real `qa.check`.
- One test runs the real `qa.run_qa` on a real built film.
- **Reviewer, no Critical and no Warning.** It confirmed:
  - old ledgers and every reader are unaffected;
  - attribution is safe with the worker threads;
  - a real SIGINT still stops the run as before and the report says so;
  - no key reaches the report;
  - exit codes are unchanged.
- The reviewer's suggestions S1–S4 are applied: keep the previous report; advice per kind of
  stop; protected console lines; the real QA shape.
- `make check` on the tree state of this commit (P2-3 alone): see the commit.

ASSUMED — none.

DIVERGED — an extra outcome, "finished, QA failed", beyond the spec's three; the process still
exits 1.

NEXT — P2-7 and P2-6 (built and in review), then P2-2. P1-14 (a pre-existing Ctrl-C window in
`in_parallel`) is logged.

## 2026-10-14 P2-7 The picture starts fading out before the last word
CHANGED:
- `config.FINAL_TAIL_S` = `FADE_OUT_S` + 1.0 (3.5 s), asserted `>= FADE_OUT_S`.
- `assembly.scene_tail`. `scene_frames` and `build_scene_clip` take the tail; only the last
  scene's clip gets the final one.
- Every scene's picture is still made for the ordinary tail. The clip holds a Manim or Veo
  picture's last frame, and a still drifts over the whole clip. So no paid render is keyed by
  scene position.
- `qa.py`: the duration estimate adds the extra 2.1 s.
- Tests: `tests/test_final_tail.py` (new, 10); a luma-per-frame test on a built film in
  `test_closing_fade.py`; `test_cache`, `test_budget`, `test_qa`.
- D27; NEEDS_PIETRO (the extra second of stillness).

CHECKED:
- On a built 6-scene film, the first darker frame was 1.08 s before the last word ends; it is now
  1.02 s after. The film is 2.1 s longer and ends in black. The reviewer measured this
  independently.
- 18 clip names of ordinary scenes are identical to HEAD.
- Mutation checks:
  - the old behaviour, the first scene given the final tail, no tail passed, and the fade moved or
    removed: all killed;
  - after the fix: the last picture given the final tail, and the estimate looking at the final
    tail: both killed.
- **Reviewer: no Critical.** Its warning: the last scene's Manim render was keyed by the longer
  target, so appending a scene, or the first run after this change, would re-buy a Claude brief.
  Fixed by keeping picture targets on the ordinary tail.
- `make check` on this commit's tree state: see the commit.

ASSUMED — a second of stillness after the last word suits the films (pacing, D14). Pietro can
change `FINAL_TAIL_S`.

DIVERGED — none (D27 is new).

NEXT — P2-6.

## 2026-10-14 P2-6 Each narration's first second is louder than the rest
CHANGED:
- `assembly.py`: the scene clip's single-pass `loudnorm` is replaced.
  - `scene_audio_filter`, `voice_gain`, `_read_level` and `_limiter`: read the scene's own audio
    with `ebur128=peak=true`, then apply one `volume` gain to `VOICE_LUFS`.
  - An `alimiter` (192 kHz, `latency=1`) runs only when the gain would pass `VOICE_TP_DBTP`,
    followed by a make-up loop of at most 3 re-readings, capped at +3 dB.
  - Anything under -69 LUFS is left alone.
  - Readings are cached in `clips/level_<key>.json`, keyed by the narration, the chain and every
    levelling setting.
- `config.py`: `VOICE_TP_DBTP`, `LEVEL_*` and `LIMITER_*` settings.
- `utils.ebur128_summary`, shared with `qa.loudness`.
- Tests:
  - `tests/test_voice_level.py` (new, about 40);
  - `conftest.fake_ffmpeg` (answers the reading for tests that stub encodes);
  - `test_closing_fade` now also checks the last narration's first and last seconds;
  - `test_cache`: the free rebuild keeps every paid file.
- D28 (amends D12's chain); BACKLOG P2-8 and P2-9 (new), plus a P2-5 note.

CHECKED:
- First second vs the rest on the clip's voice: from +1.85 dB to 0.00 on a tone; from +1.84 to
  0.00 on pink noise; from +0.74…+2.68 to +0.01 on three synthetic voices; from +0.70…+2.58 to
  +0.14…+0.29 on three hard burst cases, where the residual is the limiter at the bursts.
- Scenes measure -18.0 to -18.2 LUFS.
- On a 6-scene film: every clip at -18.0 (before -15.8 to -17.6); the voice-only track's first
  seconds are flat; QA passes.
- Timing is sample-exact (D12): a 1-sample shift or an uncompensated limiter fails the sign test.
- The reviewer verified independently:
  - a tone's +1.85 → 0.00 at -18.0 LUFS;
  - limiter lag of 0 samples and a full-length flush;
  - paid file keys unchanged.
- Mutation checks: 20 mutants, killed. One is equivalent: `VOICE_TP_DBTP` is already in the
  limiter text.
- **Reviewer: no Critical.** Fixed after it:
  - the level cache key now covers every setting;
  - a 0.1 LU miss is accepted (a float comparison had forced an extra reading);
  - the tunables are in config;
  - a test checks that FFmpeg's alimiter has `latency`.
  The limiter text and clip keys are unchanged by these fixes (pinned).
- `make check`: 422 passed (implementer, on this exact code).

ASSUMED — real ElevenLabs speech behaves like the synthetic voices. How often the limiter
engages is not verified; the level files' `limited` field will show it on the first live run.

DIVERGED — none (D28 records the change to D12's chain).

NEXT:
- P2-2 (thumbnail), then P2-4 (README and runbook).
- P2-8: the master `loudnorm` still lifts the film's first second by about 1.8 dB, once per film.

## 2026-10-14 P2-2 Thumbnail
CHANGED:
- `thumbnail.py` (new): `make(work, failures)` writes `build/<slug>/thumbnail.jpg`, a 1280×720
  JPEG under 2 MB.
  - **Picture:** one image through `image_agent.render_still`. The subject is the first still
    scene's description, never a still rejected for good. The prompt adds a composition note,
    filled from `THUMBNAIL_COLUMN` ("No text", empty space on the left ~45%), and the style
    suffix. It is bought only when the thumbnail is stale.
  - **Fallback:** a frame of the first still or Manim clip.
  - **Title:** drawn with Pillow's bundled font. A ": " splits it into a headline and a smaller
    subtitle. Characters the font lacks get stand-ins (− → -, π → pi), and anything else is
    logged.
  - **Stamp:** covers the title, picture, style, layout, stand-ins and the Pillow version.
  - **Failures:** a failed redraw removes the stale jpg and its metadata entry.
  - `make()` returns an `Outcome` (source, reason, hint).
- `config.py`: `THUMBNAIL_*` settings.
- `metadata.py`: names the thumbnail; `drop_thumbnail`.
- `pipeline.py`: a `thumbnail` stage between metadata and QA, and a `thumbnail` line in the
  estimate.
- `run_report.py`: a Thumbnail header line, and a next step on a fallback.
- `ledger.BudgetExceeded`: the docstring names the one exception.
- `utils.remove_output`.
- README.
- Tests: `tests/test_thumbnail.py` (new), `test_run_report`, `test_still_review`.
- D29; NEEDS_PIETRO (look at the first real thumbnail); a BACKLOG note on P2-5.

CHECKED:
- Samples rendered offline from the frame fallback, on a dark and a bright stand-in: the headline
  "A Small / Lit Stage" at 89 px and the subtitle at 44 px, legible on both. I looked at both.
- Mutation checks by the implementer: over 40 mutants across three rounds, all killed. They
  include:
  - a deleted picture bought again;
  - the estimate ignoring a current thumbnail;
  - an odd font range hanging, now a test with a timeout;
  - the outcome missing from the report;
  - style left out of the key;
  - budget re-raised.
- **Reviewer:** one Critical, the D29 entry was missing. D29 now records the two deliberate
  exceptions:
  - to D16: no still critic for this picture;
  - to D10: a spent budget falls back to a frame instead of stopping, since nothing paid
    follows.
- **The reviewer's six warnings, all fixed:**
  - a rerun could buy an unused picture;
  - a stale thumbnail could stay named after a failed redraw;
  - `fit_title` could hang on an odd font range;
  - characters were dropped silently;
  - the run report didn't mention the thumbnail;
  - the prompt and the title column disagreed.
- Also applied from its suggestions:
  - a stop or Ctrl-C is never absorbed;
  - font pins are skipped on another FreeType, with portable property tests added;
  - a rejected still is never the subject;
  - redaction before cutting;
  - an opaque scrim across the column.
- Not re-reviewed after the fix round. Verified by tests and mutants, and by `make check`: 517
  passed, rerun after the container restart on 2026-10-15.

ASSUMED — the picture needs no still critic (D29), and Pietro looks at the first one.

DIVERGED — D29 departs from D10 and D16 on purpose, with the reasons recorded.

NEXT — P2-4 (README and runbook). P2-5's acceptance now covers the thumbnail's picture.

## 2026-10-15 P2-4 README refresh and the first-film runbook
CHANGED:
- `README.md`:
  - the intro covers research briefs and the two looks;
  - the agents table has the style, narration levelling and a wrap-up row (QA, metadata with
    Sources, subtitles, thumbnail, run report);
  - new "Make the first film" runbook: keys, `make smoke`, `--estimate`, the run, what to look
    at, music before publishing;
  - new "Another research film" and "Research briefs" sections;
  - a "Run report" section.
- `docs/PLAN.md`: rewritten for 2026-10-14/15.
- NEEDS_PIETRO: the first film's budget.

CHECKED:
- The runbook's estimate command, run exactly as written from the repo root: exit 0, nothing
  written. It printed the flat style, "would seed outline.json, chapter_01–05", and €2.05 /
  €5.06 without keys.
- With a dummy Google key (no calls; the estimate never calls):
  - no Veo: €3.31 typical, €10.96 worst case, which "may EXCEED" the €10 budget;
  - with Veo: €9.06 typical, €16.24 worst case.
  Recorded in NEEDS_PIETRO.
- Docs only: no code changed since `make check` passed (517).

ASSUMED — none.

DIVERGED:
- CLAUDE.md's file table (no rows for `run_report.py`, `thumbnail.py`, `topics/`) and its two
  stale "Imagen" lines are left for Pietro. It's his instruction file.

NEXT:
- **Offline MVP work is done.** The first film needs Pietro: keys and the ElevenLabs host, the
  budget, the look, music.
- Offline backlog left: P2-8, P3-4, P1-14, P2-9, P2-5.

## 2026-10-25 P3-5 Flat-safe, style-neutral picture descriptions for the first film
CHANGED:
- `topics/ai-global-workspace/chapter_01/03/04/05.json`:
  - 11 still and Veo descriptions are rewritten to drop photographic cues (mist, dew, blur, depth
    of field, a "lens" subject…), keeping each scene's subject and composition;
  - narration, concept, visual_type, outline.json, brief.md and brief.key are byte-identical.
- `script.md`: the 11 Visual lines changed to match.
- `config.py`:
  - `FLAT_PHOTO_CUES` and `STYLE_MEDIUM_CUES`, matched whole-word;
  - at merge, the review's S1 forms were added (diffused, fogged, moonbeam, realistic…) and the
    comment no longer claims every inflection is listed.
- `tests/conftest.py`: `photo_cue_problems` and `medium_cue_problems`.
- `tests/test_topics.py`, `tests/test_style.py`: checks for both lists, a self-test, and false
  friends ("flat calm sea", "oil lamp", "mistake", "macrophage").
- `docs/`:
  - D25 amendment (descriptions are style-neutral);
  - BACKLOG: P3-5 ticked with an amended acceptance, plus new P0-8, P3-11 and P1-15;
  - PLAN risk 2; NEEDS_PIETRO: three stills to watch.

CHECKED:
- Worked by implementer a3288 in two rounds, reviewed by Opus a3c18 in two rounds.
- Round 1: no Critical, 3 Warnings:
  - the lens subject was lost to the banned word "lens";
  - inflections were missing;
  - the rewrites added flat-only medium words, against D25.
- Round 2: all closed; no Critical, no Warning.
- The reviewer's probes:
  - the new checks fail on 81c59dc's chapter files (18 hits in 11 scenes);
  - a cue put back fails;
  - only visual_description changed;
  - D9: 9 stills and 2 Veo clips re-key, audio 39/39 and Manim 10/10 unchanged. Nothing has
    been bought for this film, so nothing is lost.
- Full suite: 523 passed on the worktree (orchestrator's run) and 523 passed on auto/dev after the
  merge and the S1 additions. None of the S1 forms hits any of the 29 descriptions (checked).

ASSUMED — none.

DIVERGED:
- BACKLOG's own acceptance said "rewritten into flat-vector terms". That line was the
  orchestrator's, and it contradicted D25 ("a reviewed script serves any style"). The cues were
  rewritten in neutral terms instead; the BACKLOG entry records the amendment and why.
- The design check was skipped for this task as an "exception". That was wrong (AGENT_LEDGER A5),
  and the rule is now no exceptions.

NEXT:
- P0-8 before any still is bought: every still would otherwise fall back to Manim.
- P3-11: put the word lists in front of the writer and critic, for scripts the pipeline writes.

## 2026-10-25 P0-8 A temporary genai Client closed its own HTTP client: every still would fail
CHANGED:
- `agents/image_agent.py`: `_buy` keeps `client = google_client.make()` for the whole request.
- `tests/test_genai_lifetime.py`, 4 tests:
  - the real SDK with its own httpx client, transport faked and a socket guard, for `_buy` and for
    the `reviewed_still` path;
  - an import-resolving AST guard with a self-test (9 forms flagged, 6 not);
  - a scan of agents/, scripts/ and the root modules.
- DECISIONS D30.

CHECKED:
- Found by reviewer a43d9 in P3-6's review. Reproduced independently by the orchestrator
  (scratchpad/orch/genai_lifetime.py):
  - inline: "Cannot send a request, as the client has been closed", 0 requests at the transport;
  - client kept: OK, 1 request.
- Design check a43d9 (GO-with-changes, prototyped on the base). Implementer a1297.
- On the base f2d9b23, the new tests fail: 2 with the SDK's own error, and the scan names
  image_agent.py:53.
- Review a43d9: no Critical. W1: two forms slip the guard, neither in the code (P1-18).
- Full suite: 527 passed on the worktree (orchestrator's run), and 647 passed on auto/dev with P3-6.

ASSUMED — none.
DIVERGED — none.
NEXT — P1-18 widens the guard; P3-12 runs a whole film through the real SDKs with the transport faked.

## 2026-10-25 P3-6 `scripts/preflight.py`: check every provider before money is spent
CHANGED:
- `scripts/preflight.py` (new): the D31 probes, one PASS/WARN/SKIP/FAIL line each, exit 0 only
  without a FAIL. `--image` and `--tts-sample`.
- `agents/llm.py`: `_create(..., client=None)`.
- `agents/voice.py`:
  - `SAMPLE_LINE`;
  - redact-then-cut at :55 and :61.
- `config.py`: three `PREFLIGHT_*` settings.
- `tests/conftest.py`: a `Models.retrieve` guard.
- `tests/test_preflight.py`.
- README: one line in step 2.

CHECKED:
- Implementer a1297, two rounds. Reviewer a43d9, two rounds.
- Round 1 had 1 Critical:
  - the same inline-Client bug in preflight's Google check, which found P0-8;
  - and 4 Warnings: a key prefix printed when error text was cut before redacting; the
    free-tier match; the missing-permission shape; a guard test that could go live.
- Round 2: all closed and re-probed:
  - no key prefix of 8 or more characters is printed;
  - one paid call without flags;
  - every paid request makes 1 attempt;
  - `MAX_RETRIES` is restored after Ctrl-C;
  - nothing is written outside `build/`.
- Full suites:
  - b8fca88 with P0-8 applied: 641 passed (implementer);
  - the Haiku verifier on round 1: 598 passed;
  - on auto/dev after merging P3-5, P0-8 and P3-6: 647 passed, 7 deselected (orchestrator's
    flock'd run).

ASSUMED:
- ElevenLabs error-body shapes are read from their docs, not verified live. The code gives a
  readable FAIL on any other shape (probed). P3-10 records the real ones.

DIVERGED — none.

NEXT — the first live step is `python scripts/preflight.py`, then `--image --tts-sample` (NEEDS_PIETRO).

## 2026-10-26 P0-9 The Veo start POST was retried after a timeout (D11 broken)
CHANGED:
- `agents/google_client.py`: `start_job_options()` gives `attempts=1`.
- `retries.py`: `call(..., transient=is_transient)`.
- `agents/ai_video.py`:
  - the start retries only a 429, honours Retry-After, and raises `StartAbandoned` once the run is
    stopping (not a recorded failure);
  - every start failure that may have left is recorded "may have started", including a Ctrl-C
    with the POST in flight and a press before the poll;
  - the request objects are built before the "maybe sent" window.
- `tests/test_veo_start.py`, 40 tests: the real SDK with its own client, the transport faked,
  sockets blocked, real SIGINT.
- D11 amendment.

CHECKED:
- Found by design checker ab947 (P3-10's design check). The orchestrator reproduced it: a
  ReadTimeout then a 200 gave 2 start POSTs.
- Design check (GO-with-changes): two fixes that looked right still started a second job
  (probed).
- Implementer a1297, two rounds:
  - round 1: 19 of 31 new tests fail on the base, 13 mutations;
  - round 2: W1, W2 and S1, with 7 new tests failing on round 1, 6 mutations.
- Review ab947 on round 1: no Critical; W1 and W2 then fixed. Round 2 was reviewed by the
  orchestrator: the diff was read, and it matches the report.
- Full suites: round 1 678 passed (orchestrator's run); round 2 687 passed (implementer); auto/dev
  after the merge: 687 passed, 7 deselected (orchestrator's flock'd run).

ASSUMED:
- `stopping` is checked as well as `interrupted` before a 429 retry. A retry is a new paid call.

DIVERGED:
- In round 2 the implementer changed my W2 layout. Mine was inconsistent: the line sat after the
  handler that had to cover it. Its version keeps the specified behaviour, and a test pins it.

NEXT — P1-14 r2 changes the poll's `except` to BaseException, and that merge comes next.

## 2026-11-21 P2-8 and P2-9 (redo) The master: one constant gain, and a true-peak margin
CHANGED:
- `assembly.py`:
  - shared `_level_decision`;
  - `master_chain` with a sample-exact cut;
  - `master_level` and `master_level.json`;
  - `mix_graph(voice_scale=)`.
- `config.py`: `MASTER_AAC_MARGIN_DB`.
- `qa.py`: the keyword.
- `tests/conftest.py`: `build_film(voices=, music=)`.
- `tests/test_master_level.py` (44 tests) and `tests/test_adversary_p2_8.py` (4 tests).
- DECISIONS: D12, D15 and D28 amended, D32 new.

CHECKED:
- A redo of accepted work lost in A8. The spec was the accepted design with its review fixes.
- On base, the first-narration test fails at +1.89 dB; after the fix, 0.00.
- Mutations, all killed:
  - loudnorm restored;
  - the margin dropped;
  - the key without the cut or the meter;
  - no sample cut.
- Clip and level names are pinned against the base.
- auto/dev after the merge: 735 passed (orchestrator's run).
- Not re-reviewed by Opus: it re-implements an accepted, reviewed design. The orchestrator
  checked the diff's risk points (mix_key, D9 pins).

ASSUMED — none.

DIVERGED:
- With music, the burst film reads −2.9 dBTP against the original −2.1; the test films differ.
  The config comment states the redo's own numbers.

NEXT — listen for double limiting on the first live film (D15).

## 2026-12-15 P1-14 and P3-4 (redo) accepted: Ctrl-C on the parallel path; the `seed` record
- After a container replacement (2nd), every agent commit was on its pushed `wip/*` branch (A8
  worked): nothing was lost. The test environment was rebuilt.
- auto/dev's lint gate had been red since 8078b89 (film sources committed without `make check`);
  fixed in b118228, 735 passed.
- Merged from wip/p1-14 (cherry-picked with -x): P1-14, P3-4, and their fix round.
- DECISIONS: D17 note (Ctrl-C on the parallel path), D23 amendment (seeding and the `seed` record).
- BACKLOG: P1-14 and P3-4 ticked; P1-19 new (the review's W1 and S1–S3).

CHECKED:
- Re-review (Opus): both earlier findings closed. The new assertions fail on the base and on the
  broken variants; 4 mutations of the malformed-record guard all killed.
- 16 malformed `seed` shapes, each through 3 entry points: one line, nothing seeded.
- D23's refusal still comes first (4/4).
- 14 real-signal state-table tests, 60 times each (840 runs): 0 failures, 0 hangs.
- `make check`: 749 passed on the branch (reviewer); 797 passed on auto/dev after the merge (749 plus the 48 P2-8/P2-9 tests).

ASSUMED — none.

DIVERGED:
- W1 (a directory at `seed` crashes the write paths) is a follow-up (P1-19), not fixed in the
  branch: nothing paid is at risk and the traceback names the path.

NEXT — P3-7 round 2 (in review) and P3-10 (being implemented).

## 2026-12-16 P3-10 accepted: live responses recorded, redacted, as contract fixtures (D33)
- New `recorder.py`; hooks in `agents/llm.py`, `agents/google_client.py`, `agents/voice.py`,
  `scripts/preflight.py`; `tests/test_recorder.py`, `tests/test_contract.py`,
  `tests/test_adversary_p3_10.py`, `tests/netfakes.py`; README "Contract fixtures".
- PLAN: `RECORD_LIVE=1` on the first preflight, voice sample and smoke.
- DECISIONS: D33. BACKLOG: P3-10 ticked.

CHECKED:
- Review (Opus a5ebc): 13-shape leak sweep, no leak; one Warning (the test's own guard printed the
  real key on failure), closed in fix round 1.
- Adversary (Haiku): 3 real findings (a recording overwritten on a same-second same-pid restart; a
  killed write's half file named `.json`; the import-time client still hooked offline), all closed;
  the 3 tests fail on the round-1 code and pass now.
- Mutations: 30 (round 1) and 17 (fix round) by the implementer, 32 and 16 by the reviewer.
- `make check`: 800 passed, 9 skipped on the branch (contract tests, no fixtures yet); 862 passed,
  9 skipped on auto/dev after the merge (797 + 65).

ASSUMED — macOS not run (no hard-link or redirect difference expected).

DIVERGED — none from the binding specs; the implementer's 4 small deviations were reviewed and kept.

NEXT — P3-7 round 3 (in re-review), then P3-9.

## 2026-12-16 P3-7 accepted: the pilot tool (`scripts/make_pilot.py`) and the run marker (D34)
- `make OUT --from SRC --chapters N`: a pilot topic of chosen chapters; `copy PILOT FILM`: hands a
  finished pilot's paid audio and visuals to the film build, never replacing a file.
- The pipeline now marks a run in progress (`build/<slug>/running/`, one locked marker per run).
- Merged as one commit: the redo's rounds 1–3 (07d7081, fafb3a7, 3dcce03, 7d74c76, 637d0da,
  996d5c3, ccddd56, 74dd6a6, 42ccfc4 on wip/p3-7), applied as their total diff against the auto/dev
  they merged (3bd1eef).
- DECISIONS: D34. BACKLOG: P3-7 ticked.

CHECKED:
- Round 2 review (Opus a514e): the gate inferred from leftover files was closed, but 7 of 19
  mutations survived and 4 Warnings. Round 3 spec design-checked (E1–E8, probed: lock across rename
  and SIGKILL, inheritance by children, lockf, a FIFO hanging copy).
- Round 3: 50 mutations by the implementer, all killed (after it fixed a hole in its own test);
  13 by the reviewer, all killed; the A1/A5 races pass at WORKERS=1 and default; real processes
  killed with SIGKILL, SIGTERM, SIGHUP; a child outliving its killed parent.
- `make check`: 1063 passed on the branch; 1128 passed, 9 skipped on auto/dev after the merge (862 + 266).

ASSUMED — macOS not run (BSD flock semantics relied on).

DIVERGED — copy takes LOCK_SH, not the spec's LOCK_EX (reviewed: better; two copies of one stopped
run no longer see each other as running).

NEXT — P3-9 (the build remembers `--no-ai-video`), then P3-8, P1-19.

## 2026-12-16 P3-9 accepted: the build remembers whether Veo is allowed (D35)
- `build/<slug>/ai_video` holds `on` or `off`. `--no-ai-video` once keeps a later no-flag rerun off; `--ai-video`
  (new) turns it back on. A default-on run writes nothing. `--estimate` reads the record and never writes it.
- Fix round 1 (adversary a34bb's adv_1): if the record can't be written, the run stops with one line,
  "your Veo choice (off) was NOT saved; rerun with --no-ai-video", exit 1, no traceback. The record is
  now written before the style.
- Cherry-picked from wip/p3-9: c038355, 02de3db, 046e02a, 6f0f71c.
- Spec: docs/specs/P3-9_P3-10.md (P3-9), docs/specs/P3-9_fix1.md with design check E1–E9.
- DECISIONS: D35. BACKLOG: P3-9 ticked. P1-20 (the build records' odd shapes; renumbered from a duplicate P1-19,
  now also the review's S1 and S4), P1-21 (test-order leak, confirmed on base), P1-22 (a duplicate-id check).
- CLAUDE.md's command line lists `--ai-video` (review S3).
- AGENT_LEDGER A9: the reviewers' success streak hides misses on failed or colliding writes. Rules
  adopted: the state-table rows for those (WORKFLOW), and saying whether a failing adversary test can be met
  (adversary.md).

CHECKED:
- Review a0827 (Opus): ACCEPT, no Critical or Warning. Its 19 mutations were all killed. 4 of them crashed
  on a first pattern that matched twice; I checked that each rerun pattern matches exactly once.
- Adversary a34bb: 1 real finding, fixed. Hand edits (10 forms) and a symlinked record held.
- Fix round: 12 mutations killed. I read the diff against the spec: the handler catches only RecordNotSaved.
- `make check`: 1237 passed on wip/p3-9; 1237 passed, 9 skipped on auto/dev after the merge.

ASSUMED — none.

DIVERGED — none from the binding specs. The implementer's 2 fix-round deviations were reviewed and kept.
Adversary adv_1 was replaced by the table rows: its invariant (zero Veo after a lost record) can't be met
by any implementation (D35 known limits).

NEXT — P3-8 (run report lines for the first live runs), then P1-20, P1-21, P1-22.

## 2026-12-16 P3-8 accepted: the run report lines for the first live runs (D36)
- `run_report.md` now shows:
  - an **Audio** section: narrations limited, the largest make-up boost against its cap, off-target and
    silent narrations, and the master level;
  - **still attempts** per still and in total;
  - a **Margin** column in the QA table, with the check closest to its limit named;
  - the **estimate at start** against this run's ledger, with a per-provider table when they differ.
- Merged as one commit, 15e8f3a: the total diff of wip/p3-8 (9d178fc, 68d9069, e9da4f4, a4f0726,
  ef2b3f2) against its base ef28b74.
- Specs: docs/specs/P3-8.md with design check E1–E10, and P3-8_fix1.md with E1–E4.
- DECISIONS: D36. BACKLOG: P3-8 ticked. AGENT_LEDGER: rows, and an A9 addendum (I give file:line for each
  factual claim in a spec).

CHECKED:
- Review acdb0 (Opus): ACCEPT.
  - D9 probed: clip, level-file and master names and contents are byte-identical to the base with no
    observer, a listening one and a raising one.
  - Real SIGINT and SystemExit pass through the observer and the estimate.
  - 18 own mutations; its 5 survivors became the fix round.
- Fix round: 15 tests, 6 mutations killed. I read the S1 diff against E3.
- `make check`: 1314 passed on wip/p3-8; 1314 passed, 9 skipped on auto/dev after the merge.

ASSUMED — none.

DIVERGED — none from the binding specs. The implementer's 12 round-1 deviations were reviewed and kept
(among them: margins at 2 decimals, the Audio lines as a bullet list, and qa.json writing every
non-finite number as null). Pinned-test changes are all in tests/test_run_report.py: the rows() helper,
the Audio entry in the section list, the Margin column in 3 tests, and two still notes.

NEXT — P1-20, P1-21, P1-22, then the next-stop notes for Pietro (NEEDS_PIETRO).

## 2026-12-16 P1-17, P1-21, P1-22 accepted: test hygiene
- The autouse `offline` fixture puts back `ledger._film`, `ledger._run`, `run_report._current` and
  `assembly.level_observer` after every test. test_qa's `healthy` restores `assembly.W`/`H` after its module.
- `tests/test_docs_ids.py` fails on a repeated BACKLOG or DECISIONS id, or a malformed id line.
- `tests/test_order_leaks.py` runs the two known leaky pairs, and a probe, in both orders in fresh processes.
- Cherry-picked from wip/hygiene: edab837 (→ f4c295b). Spec: docs/specs/P1-17_P1-21_P1-22.md, with design check E1–E7.
- BACKLOG: P1-17, P1-21, P1-22 ticked. No DECISIONS entry (tests only).

CHECKED:
- I read the 161-line diff against the spec.
- Implementer: 5 mutations killed.
- The whole suite in reverse file order, run by me: 1330 passed, 0 failed (the design checker had found exactly the 2
  known failures there on the base).
- `make check`: 1330 passed on wip/hygiene; 1330 passed, 9 skipped on auto/dev.

ASSUMED — none.

DIVERGED — the order tests take about 45 s, over the spec's 30 s. They were kept in subprocesses: an order leak needs a
fresh interpreter to show. A nit was left as is: test_docs_ids reads the docs without `encoding="utf-8"`, which is
harmless in a UTF-8 locale.

NEXT — P1-20 fix round (in progress), then P1-23 (brief.key odd shapes), then the next-stop notes.

## 2026-12-16 P1-20 accepted: the build records' odd shapes (seed, style, ai_video)
- Each of the three records may now be:
  - a folder;
  - a link to a folder;
  - a FIFO or device;
  - a link to nothing or a loop;
  - non-UTF-8 text.

  Each of those is one line: exit 2 for style and ai_video, a reject line for seed. It is never a
  traceback, a hang, or a silent "no record".
- A real folder in a record's place is `RecordInTheWay`: exit 1, nothing bought.
- Writers replace any link, so another build's later change can't flip this build's choice. Before
  this, it could buy Veo (review C1).
- The ai_video refusal says that deleting the record leaves the build on by default.
- A shared non-blocking reader, `utils.read_regular_text`, is also used by the pilot tool.
- Merged as one commit, 0528f6d: the total diff of wip/p1-20 (28abb89, 23690f9, 8ecbcc6, 227e6f4)
  against its base ea976bd.
- Specs: docs/specs/P1-20.md (E1–E9) and P1-20_fix1.md (E1–E6).
- DECISIONS: amendments to D23, D25, D34 and D35; D35's known-limits line replaced. BACKLOG: P1-20
  ticked; P1-23 (brief.key) is next.

CHECKED:
- Adversary a5fa5: 1 real finding (the refusal message), fixed; its file is committed.
- Review a272d: ACCEPT twice. C1 reproduced and then closed: a 7-row link matrix, with the target
  flipped after each run. 16 and then more own mutations. Both equivalents confirmed.
- Implementer: 21 + 33 mutations killed.
- I read `read_regular_text` and `_record_veo`'s link rule.
- `make check`: 1434 passed on wip/p1-20; 1450 passed, 9 skipped on auto/dev.

ASSUMED — none.

DIVERGED — none from the binding specs. All deviations were reviewed and kept. Among them: writers
replace a link to a folder instead of refusing it, because replacing the link never touches the
target.

NEXT — P1-23 (brief.key odd shapes), then the next-stop notes for Pietro.

## 2026-12-16 P1-23 accepted: brief.key and the kept brief.md (odd shapes; kept in step by construction)
- Either file in an odd shape (a folder, a link to a folder, a FIFO, a link to nothing or a loop,
  non-UTF-8) is one line, exit 2, before anything is made, `--estimate` included.
- `_stamp_brief` keeps brief.md in step with brief.key. A stale brief.md is removed at a restamp, and the
  brief is kept right after the stamp, not after the whole script.
- A stamped build never silently goes briefless. This changes D23's scenario 8 on purpose, and
  NEEDS_PIETRO says so.
- The printed restore command is shell-quoted and printed alone on the last line.
- Merged as one commit, fa0bc08: the total diff of wip/p1-23 (6872d25, f905e38, fcb83c9, 022da64)
  against its base 31d8829.
- Specs: docs/specs/P1-23.md (E1–E8) and P1-23_fix1.md (E1–E7).
- DECISIONS: a D23 amendment.
- BACKLOG: P1-23 ticked; P1-24 is new (the review's leftovers, none Critical).

CHECKED:
- **Review a0bc8, round 1:** NEEDS FIX. C1 reproduced: following the printed command wrote chapters with
  the wrong brief.
- **Review a0bc8, re-review:** ACCEPT. C1 closed, probed the other way round: the stale state is now
  unreachable, and a pasted command restores the right key.
- **Adversary a0796:** 3 of 3 real findings. All three are now tests, committed and passing.
- **Implementer:** 15 + 17 mutations killed. Pinned-test changes each come with a reason.
- **`make check`:** 1615 passed on wip/p1-23; 1615 passed, 9 skipped on auto/dev.

ASSUMED — none.

DIVERGED — none from the binding specs. All deviations were reviewed and kept. One process slip is in the
ledger: I started the acceptance suite with `&`, then stopped it and reran it properly.

NEXT — P1-24 (small), then the remaining open items in BACKLOG.

## 2026-12-16 P1-24 accepted: P1-23 review leftovers
- Two pins for mutants that had survived:
  - a hand-placed BOM brief.md, where the printed key equals what the printed command writes;
  - an odd seed brief.key, which gives a single reject line.
- Clearer way-out wording.
- make_pilot `find_source` no longer blocks on a pipe at `topics/*/brief.md`, and says what is wrong with
  an unreadable one.
- Cherry-picked from wip/p1-24: 0eac39e (→ fa37d37). Spec: docs/specs/P1-24.md, with design check E1–E3.
- BACKLOG: P1-24 ticked.

CHECKED:
- I read the non-test diff. The `iterdir` swap sees the same folders, in the same order, as `glob`, and
  also reaches a dangling brief.md.
- The design check ran the new way out as printed.
- 7 mutations killed.
- `make check`: 1625 passed on wip/p1-24; 1625 passed, 9 skipped on auto/dev.

ASSUMED — none.

DIVERGED — one nit is left as it is. The mismatch refusal prints `--brief <work>/brief.md` as a
placeholder, where it could print the real path. The wording came from my spec, so I'm noting it rather
than reopening the task.

NEXT — P1-15, P1-16 and P1-18 (small safety items), then P3-11, P3-12 and P1-19.

## 2026-12-17 P1-16 accepted: redact before cutting, everywhere
- Six sites used to cut error text before redacting it, so a key straddling the cut kept its first
  (or last) 10 characters:
  - pipeline.py's Veo, still and image fallbacks;
  - retries.py's retry line;
  - manim_agent's retime and fix-prompt text.
- All six are now `redact(...)` first. At manim :120 the whole key could reach a Claude prompt on the
  base.
- `utils.run`'s stderr tail is fixed too (review W1).
- An AST tripwire in `make check` flags any new cut of raw text.
- Leak tests per site set fake keys, take the output with `readouterr` first, and never echo a fragment.
  A subprocess test pins pytest's own failure report.
- Merged as one commit, 50d1332: the total diff of wip/p1-16 (954f341, 2987f2a, b87fe81) against its
  base 1885cd0.
- Specs: docs/specs/P1-16.md (E1–E8) and P1-16_fix1.md (E1–E4).
- DECISIONS: a P1-16 note ("redact, then cut, enforced").
- BACKLOG: P1-16 ticked. P1-25 holds the remaining gaps (an unredacted traceback, a split key, header
  reprs).

CHECKED:
- **Review a1a5b:** ACCEPT.
  - It reran the rule on base: 6 hits, then 0.
  - Each site leaked 10 characters on base (the whole key at :120).
  - It checked every route to a Claude prompt.
  - 17 of its own mutations.
- **Fix round:** I read the diff (one product line).
- **`make check`:** 1702 passed on wip/p1-16; 1702 passed, 9 skipped on auto/dev.

ASSUMED — none.

DIVERGED — none from the binding specs.

NEXT — P1-15 (a socket backstop for offline tests) and P1-18 (widen the genai guard), then P1-25.

## 2026-12-30 P1-15 and P1-18 accepted: an autouse network backstop; a wider genai scanner (D37)
- Every offline test now refuses any connect, UDP send or name lookup off-host. The loopback port of the
  configured proxy is refused too: this container's proxy is a loopback address, so "loopback is fine"
  alone would have let requests out. A swallowed refusal still fails the test at teardown.
- The four hand-copied socket guards share the record.
- The genai inline-Client scanner follows relative imports, aliases, `functools.partial`, `getattr` and the
  `google.genai.client` spellings.
- Merged as one commit, af2f956: the total diff of wip/p1-15 (5958d26, a56fb72, bf09ce4, bf8536f, 21d0e40)
  against its base 01b8151.
- Specs: docs/specs/P1-15_P1-18.md (E1–E11) and P1-15_fix1.md (E1–E6).
- DECISIONS: D37. BACKLOG: P1-15 and P1-18 ticked.

CHECKED:
- **Design check a9208.** A prototype of the backstop ran over the whole suite and caught no existing test.
  It found the proxy hole by probe.
- **Review a7aae.** It tried every route off-host in this container: the proxy as 127.0.0.1, 127.0.0.2 and
  localhost, socks, and NO_PROXY hosts going direct. All were refused. It found one Critical in the
  scanner, now fixed.
- **Fix round.** I read the scanner change. 7 mutations killed.
- **`make check`:** 1728 passed on wip/p1-15; 1728 passed, 10 skipped on auto/dev.

ASSUMED — none.

DIVERGED — none from the binding specs. A /proc snapshot of other loopback listeners is not built (it is
Linux-only), and it is listed as a known limit.

NEXT — P1-25 (in review), then the larger items: P3-11, P3-12, P1-19.

## 2026-12-30 P1-25 accepted: no key on stderr from an uncaught error; redact survives wrapped keys
- Every entry point installs a redacting `sys.excepthook`, `threading.excepthook` and `sys.unraisablehook`
  in its `__main__` block: pipeline.py, qa.py, scripts/preflight.py and scripts/make_pilot.py. The hooks
  never raise, and exit statuses are unchanged.
- On base, an uncaught error, a thread error, an unraisable exception or a KeyboardInterrupt in any entry
  point printed all three fake keys whole. Now each prints `***`.
- `redact` also masks keys broken by white space or a literal `\n`, `\r` or `\t`.
- pipeline's and make_pilot's catch-and-print paths go through `redact`.
- Merged as one commit, b823b78: the total diff of wip/p1-25 (b035486, b3b4b44) against its base a878fe1.
- Spec: docs/specs/P1-25.md, with design check E1–E7.
- DECISIONS: a P1-25 note at the end of D31.
- BACKLOG: P1-25 ticked; P1-26 holds the review's leftovers (warnings, logging's lastResort handler,
  `SystemExit("text")`, and an unpinned repr).

CHECKED:
- **Review a7892: ACCEPT.** It probed hostile cases: a recursive `__str__`, a redact that fails, a closed
  stderr, a 20 MB traceback. Exit codes were exact. It found no false positive over hashes, UUIDs or
  key-like prose, and no straddle leak at any split. 15 own mutations.
- **Implementer:** every mutation killed.
- **`make check`:** 1754 passed on wip/p1-25; 1780 passed, 10 skipped on auto/dev.

ASSUMED — none.

DIVERGED — none from the binding specs.

NEXT — P1-26 (small), then the larger items: P3-11, P3-12, P1-19.
