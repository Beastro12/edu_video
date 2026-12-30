# Decisions

Each entry: what, why, evidence. Add new entries; don't rewrite old ones.

**D1 — Audio first.** Narration is generated before visuals; its measured length sets
each scene's length. Why: visuals and voice drifting out of sync is the most common
failure in generated video.

**D2 — Level the voice before ducking.** Each scene's narration is loudness-normalised
to `VOICE_LUFS` before mixing. Evidence: without it, ducking measured only ~3 dB on a
quiet voice, because `sidechaincompress` uses an absolute threshold. With it: ~10 dB.

**D3 — Stills are the default visual (~60%).** Slow-drifting AI images, Manim ~30% for
diagrams with ≤5 words on screen, Veo ≤1 per chapter. Why: sleep viewing is broken by
busy labelled diagrams, and Veo is priced per second. Risk: the critic reads text, not
images, so a still can show wrong physics (see P1-5).

**D4 — Chapters, not one-shot scripts.** 10–20 min is ~1,200–2,400 words plus visual
descriptions; one call risks truncation and drift. Writer receives the previous
chapter's last two narrations for continuity.

**D5 — Crossfades sit in silence.** `XFADE_S < TAIL_S` is asserted in config, so the
overlap never covers narration.

**D6 — Equal-power music crossfades (`qsin`).** Evidence: a linear crossfade dipped
~3 dB at the loop point; `qsin` measured flat (−18.7 / −18.9 / −18.2 dB).

**D7 — Fallback chain Veo → still → Manim.** One failed generation never stops a film.

**D8 — Forced tool use for structured output** from Claude, not "reply in JSON".

**D9 — Cache by content, not by scene number.** Per-scene files live in `audio/`,
`visuals/` and `clips/`, named by a hash of the inputs that produced them (narration text
+ voice settings; prompt + model; input file bytes + exact FFmpeg filters). Fixed-name
outputs (`narrated.mp4`, `music_bed.wav`, the final video) carry a `<name>.key` stamp and
are rebuilt when it doesn't match. `script.json` records a hash of the chapter files it
came from. Why: scene-number keys reused a stale mp3 after a narration edit, and a
chapter gaining a scene shifted every later scene onto another scene's files (P0-1).
Evidence: `tests/test_cache.py` — inserting a scene in front buys only that scene's audio
and image; editing one narration rebuilds one clip, `narrated.mp4` and the final.
Still/Veo keys leave out the scene type and target length because those generators never
see them, so a narration-only edit doesn't re-buy the image. Manim keys include the whole
brief (narration and target length), so editing a Manim scene's narration also re-runs its
Claude call and render. Two scenes with identical `visual_description` share one still or
Veo clip. Cost: old versions stay on disk until `build/<slug>/` is cleaned.

**D10 — One spend ledger, checked before every paid call.** `build/ledger.jsonl` is shared
by all videos and `BUDGET_EUR` caps its total, so the cap holds across reruns and topics.
A call is checked with its worst case (Claude: estimated input + full `max_tokens` output)
and recorded only after it succeeds, with actual Claude token usage. `BudgetExceeded` is
not a failed generation: the Veo → still → Manim fallback re-raises it (D7 unchanged for
real failures). Prices (2026-09-27, secondary sources; verify): Claude Sonnet 5 $2/$10 per
MTok (Anthropic's model table); ElevenLabs Multilingual v2 $0.10/1k chars; Imagen 4
Standard $0.04/image; Veo $0.40/s; USD→EUR 0.92. Evidence: `--estimate` for a 15-min film
gives ~€2 without Google, ~€17 with Veo (5 × 8 s clips ≈ €14.7), so Veo is most of the cost.
Known limits: check-then-call is not atomic (across threads or processes), so parallel
work could overshoot by the calls in flight; P1-5 must reserve the cost under a lock. Failed
calls are assumed unbilled and not recorded, except a Veo job that times out: it keeps
running on Google's side, so it is recorded as spent. `build/` is anchored to the project
folder so a different cwd can't start a fresh ledger. The Veo daily cap (P0-7,
`VEO_MAX_PER_DAY`) is counted from the same ledger and shares its weakness: a clip counts
once its job ends (up to 10 min), so two runs at once could each make 2. A Veo start that
fails with a 5xx or timeout is counted as possibly started (it may have been accepted).

**D11 — Use each SDK's own retry loop; one small helper for the rest.** Transient errors
are retried up to `MAX_RETRIES` (4) with jittered exponential backoff; anything else
(400/401/403/404/422, safety refusals) fails on the first try.
- Anthropic: the SDK's built-in retries with `max_retries=4` (408/409/429/5xx, timeouts and
  connection errors; its own 0.5 s → 8 s curve; honours `retry-after`).
- Google: google-genai's `HttpRetryOptions` (off unless configured — verified in 2.25.0) from
  the same config values: 408/429/5xx, timeouts and failed connects (not other dropped
  connections). Requests time out after `GOOGLE_TIMEOUT_S`; the SDK has no timeout otherwise.
- ElevenLabs (`requests`) and Veo file downloads (which bypass the SDK's retry loop):
  `retries.py`, honouring `Retry-After`, capped at `RETRY_MAX_S`.
- The POST that starts a Veo job is retried only on 429 (job refused). A 5xx can arrive after
  Google accepted the job, and a retry would start and bill a second one (~€2.94). Once a job
  has started, losing it (poll failure, timeout) records it as spent (D10).
Why not one wrapper around everything: the SDKs already classify errors and retry inside the
call; wrapping them again would multiply attempts. Evidence: `tests/test_retries.py` drives
the real Anthropic and Google SDKs through mock HTTP transports and counts requests, and
checks that one call is recorded once however many attempts it took. Residual risk: a
Claude, ElevenLabs or image POST that times out after the provider did the work is retried
and may be billed twice; the ledger records it once.
- **Amendment (P0-9, 2026-10-26): the Veo start is one attempt; only a 429 is retried, by our
  own code.**
  - **Measured on google-genai 2.25.0.** The SDK's retry predicate (`_api_client.py:575-578`)
    retries a transport timeout or a connect error whatever `http_status_codes` says. So the old
    `HttpRetryOptions(attempts=5, http_status_codes=[429])` sent the start POST again after a
    ReadTimeout. That can start and bill a second job (about €2.94) while the ledger counts one.
  - **`HttpOptions()` without `retry_options` is no fix:** it falls back to the client's own
    loop, which retries 5xx.
  - **Now:**
    - `start_job_options()` gives `attempts=1`.
    - `ai_video` retries only a 429, through `retries.call(..., transient=<429 only>)`. It
      honours `Retry-After`, and starts nothing once the run is stopping (`StartAbandoned`, which
      is not recorded as a failure, D19).
  - **Recording.**
    - A start that fails after the request may have left is recorded "may have started",
      whatever the error type, including a Ctrl-C with the POST in flight and a press before the
      poll begins. Then it is re-raised (D10).
    - Not recorded, because they are provably pre-send or refused: ConnectError, ProxyError and
      PoolTimeout (httpcore 1.0.9 raises them before any request byte is written), a 4xx, and
      our own argument errors.
    - ConnectTimeout is recorded anyway, on purpose: a false record costs budget headroom and
      one daily clip, never money.
  - **Polling and the download keep their retries;** they are reads.
  - **A test pins the SDK behaviour,** so an upgrade that changes the predicate is noticed.

**D12 — Sample-exact scene timing; test audio as decoded samples.** Each scene is a whole
number of video frames (`scene_frames`: lead-in + narration + tail, rounded up) and its audio
exactly that many samples (48 kHz / 30 fps = 1600 per frame): `adelay` → `loudnorm` →
`asetpts=N/SR/TB` → `apad`/`atrim` to the sample, video capped with `-frames:v`.
`crossfade_concat` trims each clip's audio to its video length (dropping AAC's end padding)
and counts offsets in whole frames (an offset printed as "2.067" for 2.0667 s started the
fade a frame late). The final mix re-stamps after `loudnorm` too. *(Amended by D32, P2-8: the
final mix has no `loudnorm`. Its master is one `volume` gain, plus a limiter when needed, then
`asetpts=N/SR/TB`, `apad` and `atrim` to the film's exact sample count. Without the cut, `amix`
followed by AAC with the video copied ends 60–110 ms early.)*
Evidence (FFmpeg 6.1.1): `loudnorm`'s output timestamps are not continuous: after a short
final frame the next timestamp jumps a whole 100 ms block (`ashowinfo`), and with `adelay`
after it the lead-in silence had no timestamps at all. FFmpeg drops samples when cutting by
time, so clip audio decoded short (a 3.39 s clip to 2.84 s, voice at 0.04 s instead of
0.60 s; with only the reorder, 3.06 / 3.344 s narrations still lost 27 / 40 ms) and the final
mix lost 39-75 ms. Players honour the timestamps, so one clip sounds right; the crossfade
chain works on samples, so every scene moved the next one's voice: 3 scenes gave narrated.mp4
10.26 s of audio under 11.93 s of video, and the reviewer measured 1.06 s over 40 scenes.
Even with exact clips, AAC end padding (≤ 21 ms per clip) added up to +0.22 s over 40 scenes
until the crossfade trimmed it. Now: every clip's decoded audio equals its video within one
AAC frame, onset 0.60 s, and in a 12-scene chain the last voice starts within 30 ms of where
it should (tests measure decoded samples via `decoded_audio`, never container durations).
Voice level is kept (−18.2 vs −18.6 LUFS on a test tone; D2 holds). Side effect: `loudnorm`
after a lead-in lifts each scene's first ~1.5 s by ~1 dB (reviewer, steady noise); harmless
to ducking. Scenes are now up to one frame (33 ms) longer than lead-in + narration + tail.

**D13 — Stills from the Gemini image model; Veo 3.1.** Stills are generated with
`generate_content` (`response_modalities=["IMAGE"]`, 16:9, `IMAGE_SIZE` 1K) on
`IMAGE_MODEL` (default `gemini-3.1-flash-image`); a non-PNG answer is converted to PNG; an
answer without an image falls back to Manim (D7). Veo defaults to `veo-3.1-generate-preview`
and is called with `source=GenerateVideosSource(...)`. Evidence: verified locally,
google-genai 2.25.0 refuses `generate_images` (Imagen) in Gemini-API-key mode before sending
anything, so with the old code every still silently became Manim, undoing D3. Not verified
(Google's pages are unreachable from the sandbox; several secondary sources agree): the Gemini
API shut down Imagen 4 on 2026-08-17 and Veo 3.0 on 2026-06-30; model names and prices
(~$0.067 per 1K image, Veo $0.40/s) — all marked "verify" in config.py, checked by P0-3.
Veo's clip length is left at the model default (8 s assumed in the ledger) rather than
sending `duration_seconds`, which isn't verified for Veo 3.1 and isn't covered by the smoke
test (it runs without Veo).

**D14 — The crossfade sits in silence on both sides.** `XFADE_S` must be shorter than
`LEAD_IN_S` as well as `TAIL_S` (both asserted). D5 only guarded the tail: with lead-in 0.6 s
and a 1.2 s crossfade, every narration began halfway through the crossfade, so its first
0.6 s was faded in by `acrossfade` (measured by qa.py: silence for 0.6 s, then the voice at
−30 → −19 dBFS across the rest of the fade, in all 5 crossfades of a test film) while the
picture was still dissolving. Now lead-in 1.4 s and tail 1.4 s (were 0.6 / 1.8): 0.2 s of
silence on each side of every crossfade, 1.6 s between narrations (was 1.2), each scene 0.4 s
longer. The values are a pacing choice (NEEDS_PIETRO); the constraint is the decision.

**D15 — QA measures the film, not the settings; master ceiling −2 dBTP.** qa.py's ducking
check first requires the film's mix stamp to match what `add_music` would make now from the
folder's narration and bed (else: fail, rebuild). It then renders the one shared `mix_graph`
before the master with the voice muted after it keys the sidechain (the music exactly as
wired), adds the master's per-window gain (film level − pre-master level), and compares the
music under speech with real pauses (≥ `QA_PAUSE_S` of silence). Evidence: a first version
compared the bed with vs without the sidechain from config; the reviewer showed a film mixed
with no ducking and one mixed with the raw bed both passed at 10.5 dB. Now both fail; the
healthy test film reads 10.8 dB (D2: ~10 dB by hand). `blackdetect` uses `pix_th` 0.05: at
0.10 the Manim background (#0f1419) alone counted as black. Master true-peak ceiling −2.0
(was −1.5): bursty pink noise through the master measured −1.2 dBTP at −1.5 (QA limit −1.0)
and −1.8 at −2.0, loudness unchanged (−16.6 / −16.7 LUFS). Limits: the check trusts the
stamp (a film replaced after mixing, with other music under the speech, would not be seen,
since the voice dominates both renders there), and it needs pauses of `QA_PAUSE_S` + 0.2 s
between narrations (asserted in config). Real music is untested until the first live run.
- **Amendment (P2-8, P2-9; 2026-11-21).**
  - The master is one constant gain (D32).
  - Its ceiling is `MASTER_TP_DBTP` (−2.0) less `MASTER_AAC_MARGIN_DB` (2.0): the limiter sits at
    −4.1 dBFS, and the decision on whether the gain needs a limiter uses −4.0.
  - **Why:** the AAC encode after the limiter raises the true peak again, by 0.0–2.9 dB on dense
    bursts.
  - **Margin sweep,** worst encoded true peak over four burst films:
    - 2.0 → −1.7 dBTP (QA allows −1.0);
    - 1.5 → −1.0;
    - 1.0 → −0.2;
    - 0 → +0.4.
  - **Limits:** the margin is empirical, measured on FFmpeg 6.1.x; its test skips on other
    versions.
  - **Open:** speech is now limited twice. The voice may peak at −2 dBTP at −18 LUFS (D28), while
    the master holds −4 at −16. Judge it on real ElevenLabs speech before changing
    `VOICE_TP_DBTP`, because that change re-keys every clip.

**D16 — Every still is reviewed by Claude (vision) before it is used.** Answers D3's risk
("the critic reads text, not images, so a still can show wrong physics"). The reviewer sees a
≤1024 px JPEG preview plus the scene's concept and description, and rejects text/letters,
physically wrong depictions and anything unsettling for sleep viewing. A rejected still is
regenerated with a prompt that says what to show (naming "letters" can make the model draw
some) plus the earlier problems, up to `STILL_REVIEW_RETRIES` (2) times; then the scene falls
back to Manim (D7 extended). The decision is cached per scene in `visuals/review_<key>.json`,
keyed by everything both models are given (prompt, concept, models, reviewer prompt/schema),
written after every attempt so a crash or rerun never pays twice; `manifest.json` links it.
Cost: one extra image (~€0.06) and one review (~€0.01) per rejected attempt; the image cost
estimate uses a fixed `EST_IMAGE_TOKENS` because base64 counted as text would look like
tens of thousands of tokens. Not verified live: reviewer strictness on real images.

**D17 — Generate scenes concurrently; reserve budget, serialise Veo.** Narration for all
scenes, then visuals for all scenes, run on `WORKERS` threads (`pipeline.in_parallel`,
results in scene order). The first failure stops the run at once: calls not yet started are
cancelled and, until the calls in flight have finished, `ledger.stopping` refuses any new
reservation (then it clears, so a later run in the same process starts clean). A started Veo
job is only abandoned on Ctrl-C (`ledger.interrupted`); otherwise it finishes and is cached,
since abandoning it would waste a paid clip. Two scenes with the same cache key are made once (`utils.output_lock`; the other waits
and finds it cached); temp files carry the thread id; JSON writes are atomic. Clip rendering stays
sequential (FFmpeg already uses the cores). Every paid call now *reserves* its estimated
cost under the ledger lock (spent + held by calls in flight + this call ≤ budget) and records
its actual cost before releasing the hold, which closes D10's check-then-call gap within a
process. Veo jobs run one at a time so the daily cap can't be raced. Evidence: 8 concurrent
narrations with room for 3 bought 8 before, exactly 3 now; 8 scenes (TTS + image, 0.2 s fake
latency) took ~3.5 s sequentially and ~1.35 s on 4 workers. Still open: two separate
processes share the ledger file but not the lock.

- **Ctrl-C on the parallel path (P1-14; 2026-11-21).** Ctrl-C no longer raises inside
  concurrent.futures or threading. CPython 3.11 can leave a started worker unjoined
  (`_adjust_thread_count` starts the thread before registering it), or end the shutdown wait
  without recording a Veo job. So on the main thread, and only while SIGINT is Python's
  default, `in_parallel` installs a handler that only records the press; the main loop does
  the rest:
  - It stops submitting, cancels what is queued, raises `stopping` and `interrupted` (a Veo job
    in flight gives up and is recorded as assumed billed, with its film and run), and waits for
    the futures in flight in `PARALLEL_POLL_S` steps.
  - End order: shut the pool down, raise the guard, clear the flags, restore the handler, then
    raise. A press is never turned into a normal return.
  - Precedence: whichever came first wins. A press first raises KeyboardInterrupt; a worker
    failure first is re-raised with a note that Ctrl-C was pressed.
  - The handler never touches the Events while the main thread is inside their `set`/`clear`
    (that deadlocks). A second press is harmless; Ctrl-\ kills at once and loses the ledger
    entries of calls in flight.
  - Under nohup, with a custom handler, or off the main thread, nothing is installed. The
    sequential path has no handler; ai_video's poll records "assumed billed" under
    `except BaseException` and re-raises.
  - Known limit: a press in the few bytecodes after the handler is restored raises a bare
    KeyboardInterrupt, with no failure note.

**D18 — Scene clips are fast intermediates; the drift keeps zoompan on a 3× upscale.**
The numbers here come from one run of `scripts/bench_stills.py` (4 cores; a 20 s scene at
1080p30; the still is a seeded, textured 1344×768 test image, a hard case). Times are the
fastest of 3 runs and vary up to ~8% between runs; SSIM, sizes and motion repeat exactly. "Clip"
is `build_scene_clip`, "film" the film's own encode of that clip in `crossfade_concat` (medium
crf 18, unchanged). Film SSIM is against a lossless render of the same drift, on the frames
between the film's fades; "detail" is the variance of the Laplacian of the middle frame
(higher = sharper). Cells are pan / push-in.

| drift, clip encoder | clip s | film s | jitter px | film SSIM | detail | clip MB |
|---|---|---|---|---|---|---|
| 3× zoompan, lossless (reference) | 8.13 / 8.10 | 15.10 / 19.56 | 0.682 / 0.457 | – | 1746 / 1995 | 368 / 785 |
| 3× zoompan, medium crf 18 (was) | 15.06 / 18.01 | 14.30 / 17.35 | 0.685 / 0.470 | 0.99752 / 0.99670 | 1684 / 1848 | 15.7 / 25.0 |
| 2× zoompan, medium crf 18 | 17.51 / 16.86 | 16.36 / 17.27 | 0.833 / 0.530 | – | 1702 / 1892 | 20.8 / 29.0 |
| 1× zoompan, medium crf 18 | 12.17 / 15.16 | 13.12 / 16.17 | 1.181 / 0.733 | – | 1688 / 1922 | 16.1 / 27.1 |
| 3× zoompan, veryfast crf 18 | 8.37 / 9.10 | 14.63 / 17.20 | 0.686 / 0.456 | 0.99585 / 0.99480 | 1694 / 1769 | 11.8 / 20.9 |
| 3× zoompan, veryfast crf 16 | 8.47 / 8.88 | 13.59 / 16.76 | 0.684 / 0.463 | 0.99679 / 0.99582 | 1688 / 1799 | 14.5 / 28.5 |
| **3× zoompan, veryfast crf 14 (now)** | **8.42 / 9.31** | 13.18 / 17.46 | 0.683 / 0.465 | 0.99745 / 0.99636 | 1680 / 1821 | 18.1 / 39.8 |
| 3× zoompan in yuv444p, veryfast crf 14 | 15.95 / 15.99 | 14.62 / 17.65 | 0.199 / 0.289 | 0.99761 / 0.99605 | 1784 / 1923 | 21.1 / 40.4 |
| `perspective` cubic, veryfast crf 14 | 17.81 / 17.88 | 16.55 / 24.36 | 0.050 / 0.020 | 0.99721 / 0.99690 | 1716 / 2231 | 38.3 / 123 |
| `perspective` linear, veryfast crf 14 | 13.72 / 12.77 | 16.15 / 23.83 | 0.059 / 0.021 | – | 1313 / 1647 | 41.5 / 116 |

- **Speed.** The clip's x264 encode, not zoompan, was most of the clip step (lossless
  ultrafast: 8.1 s). Chosen: still and Manim clips use `CLIP_X264` = veryfast crf 14: clip step
  −44% / −48% (43–49% in each of the five runs made, two of them with unseeded images); Manim
  −13% (3.61 → 3.15 s). The film's encode is unchanged and now takes 1.6–1.9× as long as the
  clip, so a still scene end to end (clip + film) is −26% / −24% (29.4 → 21.6 s, 35.4 → 26.8 s).
  A faster film encode is P1-9.
- **Quality.** Film SSIM −0.00007 / −0.00034 (Manim 0.99987 → 0.99984). veryfast crf 16 and 18
  were as fast but lost 0.0007–0.0019. Veo-like footage (grainy 720p24, stretched) loses 0.0067
  through two fast encodes (0.96858 → 0.96191), so Veo clips keep `FILM_X264`: at most
  `VEO_MAX_PER_DAY` per film, their speed doesn't matter (`assembly.clip_encoder`).
- **Motion.** Jitter is set by the drift filter, not the encoder (was and now within 0.01 px of
  each other, and within 0.013 px of the lossless render). zoompan keeps its crop on the
  chroma grid of its input, which the pipeline's `format=yuv420p` makes yuv420p, so even at 3×
  the drift moves in steps of 2 px of the upscale: on the pan the picture stands still on 57%
  of frames and jumps 0.733 px on the rest (mean 0.318 px/frame); in the push-in it moves back
  and forth (in the worst of the 8 strips, 75% of its moves go against the drift). A smaller
  upscale saves at most 20% (measured at the old encoder) and is jerkier (2×: +22% / +13%;
  1×: +72% / +56%), so 3× stays (`KEN_BURNS_UPSCALE`). Alternatives, each at 1.4–2.1× the
  clip time: zoompan in yuv444p halves the jumps (0.366 px; jitter 0.20 / 0.29); FFmpeg's
  `perspective` (positions to 1/256 px) glides (moves on every frame of the pan, never
  backwards; jitter 0.05 / 0.02), with cubic interpolation as sharp as today and with linear
  cheaper but softer (detail −22% / −10%). Whether today's stop-go is visible needs eyes on a
  screen: P1-10, NEEDS_PIETRO.
- **Disk.** Intermediate clips +15% / +59%. The clip cache key includes the encoder, so an
  existing build re-renders its clips once (no paid call) and the old ones stay until pruned
  (P2-5).
- **How motion is measured**, and three mistakes not to repeat. Per frame, the column means of
  the middle third; per 240 px strip, the shift between consecutive frames from the slope of the
  cross-spectrum's phase (checked on each run against independently made known shifts: off by
  ≤ 0.0001 px full width, ≤ 0.0022 px on a strip); jitter = std of the frame-to-frame change of
  that shift, median over 8 strips; shifts past 3 px are failed estimates (< 1%), dropped and
  counted. The first benchmark (i) fitted a parabola to the correlation peak at 480 px width,
  which pulls towards whole pixels, (ii) used unseeded test sources, so its numbers could not
  be reproduced (the P1-6 review's Critical), and (iii) an intermediate version measured the
  push-in on a 480 px strip, where motion isn't uniform, so the estimate moved with wherever the
  encoder left detail (0.54 → 0.65 px for identical motion).

**D19 — A failed paid generation is recorded, not re-attempted (P1-7).** Before, only
successes were cached, so every rerun asked Veo (and the image model) again for scenes that
had already failed, paying or waiting up to 10 minutes each time. Now `ai_video.render_scene`
and `image_agent.render_still` record a failure under the cache key of the generation itself
(`failures.json`, per film) and later runs raise `FailedEarlier` at once, which `make_visual`
treats like the failure (still, then Manim). Recorded at the generation call, not in
`make_visual`: a still's review is a separate Claude call, and a Claude outage must not make
later runs throw away a still that was bought. Not recorded: `BudgetExceeded`,
`DailyCapReached` (nothing was asked of the provider) and anything while Ctrl-C is stopping the
run; a still Claude rejects is already kept by P1-2's review log. Only errors about the request
itself are recorded (`failures.lasting`: a safety filter, an invalid prompt, no image or video,
a Veo job that never finished). Transient errors (`retries.is_transient`, D11, and any other
httpx transport error) and this machine's errors (OSError, a failed FFmpeg command) are not:
asking again may well work, and a network outage must not push a whole film to Manim. Every
skip is logged with the error and the `--retry-failed` hint. Under `--retry-failed`, a key that
fails again in that run isn't asked twice (two scenes sharing a picture pay once). Error text
is redacted of API keys before it is saved or logged (`utils.redact`, applied in `log()`).
`--estimate` counts the fallback for such scenes, including a failure on a later review
attempt.

**D20 — No Veo 4 found; Veo 3.1 stays the default, Veo 3.1 Lite is ready (P1-12; updates
D13's Veo settings).** Pietro asked to look at Veo 4 as a substitute for Veo 3. (He meant
ElevenLabs' Eleven v4, D21; this entry stands as a check of the Veo options.) Evidence,
2026-09-29 (Google's own pages are unreachable from this sandbox):
- **No Veo 4 found.** google-genai 2.25.0 is the latest release (PyPI's JSON API, fetched
  2026-09-29: released 2026-09-22). No "Veo 4" or "veo-4" string appears anywhere in it,
  though that only shows its tests don't use one. Several secondary sources say Google hasn't
  announced a Veo 4.
- **Veo models in the SDK's tests:** `veo-3.1-generate-preview` (called "latest" in
  `tests/models`, including the only 1080p test on the Gemini API path),
  `veo-3.1-lite-generate-preview` (called "latest" for the Gemini API in `tests/shared`), and
  `veo-3.1-lite-generate-001` (Vertex only).
- **The request** (verified in the SDK's code; not verified live): the Gemini API path sends
  `resolution` (720p/1080p), `duration_seconds` and `negative_prompt`. It raises on
  `generate_audio` ("only supported in Gemini Enterprise Agent Platform"), so every Veo clip
  is paid with audio even though assembly discards it. The SDK doesn't check options per model,
  so whether the API accepts Lite at 1080p is not verified.
- **Prices** (not verified, secondary sources that agree; USD per second, with audio):

  | model | 720p | 1080p |
  |---|---|---|
  | Veo 3.1 Lite | 0.05 | 0.08 |
  | Veo 3.1 Fast | ~0.10 | not found |
  | Veo 3.1 | 0.40 | 0.40 |

  Gemini Omni Flash (~$0.10/s at 720p) uses a different API (Interactions) that the SDK's
  `generate_videos` doesn't cover, so it would need new code: not pursued.

Chosen: **no substitute is better than what we have.** `veo-3.1-generate-preview` stays the
default (the full model); Lite is the cheapest tier and nobody has seen its picture, so
choosing it is Pietro's call (NEEDS_PIETRO). Prepared either way:
- `VEO_RESOLUTION` (the film's 1080p) is sent explicitly and is part of the clip's cache key;
  a height other than 720/1080 fails at start-up.
- Prices are kept per model and resolution (`VEO_USD_PER_SECOND`); an unlisted pair is priced
  at the priciest rate.

Numbers from `--estimate` for a 15-min film: Veo 3.1 is €8.85 typical, €15.16 worst case
(Veo €5.89 for 2 clips); Lite is €4.14 and €10.45 (Veo €1.18). One 8 s clip costs ~€2.94 with
Veo 3.1 and ~€0.59 with Lite. The daily cap counts every Veo clip whatever the model.

**D21 — Eleven v4 ready as a switch; `eleven_multilingual_v2` stays the default (P1-13).**
Pietro asked about "ElevenLabs Veo 4" as a substitute for v3: ElevenLabs' Eleven v4. Evidence,
2026-09-29 (elevenlabs.io is blocked from this sandbox; ElevenLabs' own SDK 2.70.0, released
2026-09-28, doesn't name it yet). From several secondary sources that agree, most quoting
ElevenLabs' v4 docs (not verified):
- Launched 2026-09-28, as `eleven_v4` and `eleven_v4_turbo`.
- Built for long-form consistency ("a full audiobook sounds like a single take"); up to 10,000
  characters a request; 90+ languages.
- **Only two voice settings, Stability and Similarity: no speed control.** Pace comes from the
  text: `[slowly]`, `[pause]`, an ellipsis.
- $0.08 per 1,000 characters at list price, against the $0.10 in our config for Multilingual v2
  (both "verify"); a launch price of $0.022 until 2026-10-12.

Chosen: **the default stays `eleven_multilingual_v2`**, because our slow sleep pacing is its
`speed` 0.85, and WORDS_PER_MIN (120), which sizes every script, assumes that pace. v4 might
read faster, and nobody has heard it. Switching is `TTS_MODEL=eleven_v4` in `.env`:
- a model's request carries only the settings it takes (`TTS_SETTINGS_ACCEPTED`), so v4 is sent
  stability and similarity only, never a `speed` it may reject;
- the cache key hashes the settings actually sent, so the default's key is byte-identical to
  before and no narration already paid for is bought again; another model is another file;
- prices are per model (an unlisted one at the priciest rate).

An opt-in live A/B check (`pytest -s -m live_voice tests/test_live_optin.py`, about €0.12)
renders the same line four ways: the current model; v4; v4 with a `[slowly]` tag; and v4 sent
`speed` too, which tests the report that it has none. It prints each one's words per minute.
The opt-in checks (this one and the one Veo clip) now live in their own module: in
`test_live.py`, the module-wide `live` mark made `make smoke` run them too (P1-13 review; the
Veo one had been exposed since P0-7). An offline test reads the Makefile and checks that `make
smoke` selects neither.

**D22 — The film encode stays x264 medium crf 18: no faster setting meets P1-9's bar; Veo
clips get their own encoder setting.** P1-9 asked for a film encode ≥40% faster, with SSIM
within 0.0005 of today's for stills, Manim and Veo clips and files at most 25% bigger. The gates
were fixed before the data. Measured on 2026-09-30 with `scripts/bench_stills.py --film` on a
20 s scene of each kind: pan and push-in stills, a real Manim render, and a Veo-like grainy clip.
Each kind's clip is as the pipeline makes it; only the film encode varies. The runs:
- the main grid, all kinds: the fastest of 3 runs, the default then; the header didn't print
  it yet. The tool's 10-minute limit stopped it after 3 Veo rows.
- the Veo rows, `--film ai --repeats 1`;
- the tunes, `--film ai push-in --tunes --repeats 1`, with its own medium baseline (push-in
  23.73 s);
- crf 15.5, `--film pan push-in --repeats 2` and `--film manim ai --repeats 1`, with
  `--encoders medium:18,veryfast:15.5`: its own baselines (pan 18.52 s, push-in 23.73 s).

SSIM and sizes repeat exactly between runs; times are compared with the baseline of the same
run. This machine ran ~24% slower than in D18. Changes against medium crf 18
(pan / push-in / Manim / Veo):

| film encoder | still encode time | SSIM Δ | size Δ |
|---|---|---|---|
| fast crf 17 | −11% / −11% | +0.0001 / +0.0000 / 0 / +0.0022 | +4% / +14% / 0 / +7% |
| faster crf 17 | −20% / −27% | −0.0002 / −0.0002 / −0.0000 / **−0.0062** | −1% / +5% / 0 / −4% |
| faster crf 15 | −21% / −20% | +0.0003 / +0.0005 / 0 / +0.0013 | +22% / **+42%** / +5% / +17% |
| veryfast crf 16 | −49% / −46% | **−0.0007 / −0.0006** / −0.0001 / **−0.0101** | −6% / +5% / 0 / −10% |
| veryfast crf 15.5 | −50% / −50% | −0.0004 / −0.0004 / −0.0001 / **−0.0071** | +1% / +16% / 0 / −3% |
| veryfast crf 15 | −50% / −44% | −0.0002 / −0.0001 / −0.0001 / **−0.0052** | +7% / **+26%** / +5% / +3% |
| veryfast crf 14 | −50% / −47% | +0.0000 / +0.0002 / −0.0000 / **−0.0027** | +18% / **+46%** / +5% / +14% |
| veryfast crf 13 | −51% / −47% | +0.0002 / +0.0004 / −0.0000 / −0.0003 | **+32% / +68%** / +9% / **+26%** |
| veryfast crf 15, tune grain | — / −41% | — / +0.0010 / — / +0.0003 | — / **+161%** / — / **+51%** |
| veryfast crf 15, tune film | — / −51% | — / −0.0001 / — / **−0.0051** | — / +26% / — / +3% |

(fast crf 16, faster crf 16, and veryfast crf 14 with tune grain or film do no better; every
row is in the script's output.)

- Only `veryfast` saves ≥40%.
- At that speed, the Veo-like clip's grain keeps its quality only at crf 13, where still files
  grow 32–68%. `tune grain` keeps quality but makes files 1.5–3× bigger.
- crf 15.5 passes every gate for stills, and the quality and size gates for Manim (whose encode
  gets only 12.5% faster); it fails only the Veo quality gate.
- The textured test image is a hard case. Real, dark, low-contrast stills compress better, so
  the size growth is likely smaller in films; not measured.

Chosen: **no change** (`FILM_X264` stays medium crf 18). The trade-off is Pietro's (NEEDS_PIETRO):
half the film encode for bigger uploads (crf 13), or for Veo scenes a little softer (crf 15.5).

One change so that trade-off really is one line. The Veo clip encoder was `FILM_X264` itself
(D18), so a faster film setting would also have put Veo footage through two fast encodes, the
loss D18 measured. It is now its own setting, `VEO_CLIP_X264`, at the same medium crf 18, and
a test checks that changing `FILM_X264` leaves it alone. Behaviour and cache keys are unchanged.
The Veo numbers above all assume this: the clip stays at medium crf 18.

**D23 — A research brief goes in the user prompt and is stamped with the script it shaped (P3-1;
2026-10-14).** Films about recent research need facts the script model may not have:
Pietro's first topic rests on a July 2026 paper. `--brief FILE` gives the outline agent, the writer
and the critic the same markdown brief: verified facts with their sources, and hedging rules.

- **Where it goes.** At the start of the *user* prompt, between `<<<BRIEF` and `BRIEF>>>`. The
  system prompts stay fixed, so a film without a brief sends exactly what it sent before (a test
  pins the old prompts byte for byte). The critic is also told to make any claim the brief
  doesn't support more general, or remove it, as CLAUDE.md's content rule asks.
- **Caching (D9).** The outline and chapters are reused whenever their files exist. A changed
  brief would otherwise keep a script written without it, while the description cites the new
  brief's sources. So the build is stamped (`brief.key`, the brief's content key or `none`)
  before anything is written. A run with a different brief, or without one, then refuses and
  names the files to delete. Builds from before briefs count as `none`.
- **Sources.** The brief is kept as `build/<slug>/brief.md` once the script stage has run. Its
  `## Sources` list goes into the YouTube description, but only when its stamp matches. A brief
  left behind by an abandoned run never cites sources for a film written without it.
- **Not chosen:**
  - The brief in the system prompt: it would change the critic's and writer's fixed rules
    per film.
  - Rewriting the script automatically when the brief changes: it would throw away hand edits
    to chapter files, which D9 keeps.

- **Seeding and the `seed` record (P3-3, P3-4; 2026-11-21).**
  - A brief whose folder holds `outline.json` (and `chapter_NN.json`) carries its reviewed
    script. A run with `--brief` copies in whichever of those files the build lacks, never over a
    file it has, and never when the build's outline is not the folder's. Only a folder whose
    `brief.key` matches its own `brief.md` counts. The build is stamped first, so a crash
    mid-copy leaves a stamp that matches the files.
  - Seeding writes the folder's absolute path to `build/<slug>/seed` atomically, after the stamp
    and before any copy, and keeps the brief at the same point. A rerun without `--brief` (or with
    the kept copy) puts a deleted chapter or outline back from that folder with no Claude call,
    only while the build lacks a file its outline lists, the folder exists, and the folder's
    `brief.md` and `brief.key` both equal the build's stamp. Otherwise it prints one line saying
    why, and the writer fills the gap with the kept brief.
  - A first or changed stamp deletes the record first: the record belongs to the brief it was
    made under. An explicit `--brief` from another folder meets the refusal first and is never
    mixed with the record. Nothing paid is keyed by the record (D9 untouched).
  - Not chosen: re-seeding without a record by searching `topics/` for a matching `brief.key`
    (implicit, and two folders could match).

- **P1-20 amendment (2026-12-16): the seed record's odd shapes.**
  - `seed` is read by the shared rule `pipeline._read_record`. It opens O_NONBLOCK|O_NOCTTY, and
    `fstat` on the descriptor decides the type (`utils.read_regular_text`), so nothing blocks.
  - A folder, a link to a folder, a FIFO or device, a link to nothing or a loop, or non-UTF-8 text gives
    one `not seeding from the folder recorded in …: it <what it is>` line. The run goes on unseeded, and
    the writer replaces the record.
  - One trailing newline (LF, or CRLF read as LF) is stripped from the path, nothing else. A path may end
    in spaces. `_record_seed` compares what the reader sees, so a hand-edited `path\n` is not rewritten.
  - A link at `seed` is always replaced by a regular file, and its target is never touched.
  - A real folder at `seed` is `RecordInTheWay`, raised by `_record_seed` or by `_stamp_brief`'s
    delete: exit 1, one line, nothing bought. `ai_video`, `style`, `brief.key` and the report may
    already be written. A rerun refuses again until the folder is deleted.
  - The deleter still quietly unlinks a FIFO or a link.
  - `brief.key` has the same odd shapes: BACKLOG P1-23.

- **P1-23 amendment (2026-12-16): `brief.key` and the kept `brief.md`, odd shapes, and kept in step by construction.**
  - **Odd shapes.** Both files are read by `pipeline._read_record` (P1-20). Main checks them right
    after the `ai_video` read and before `--brief` is opened, `--estimate` and first runs included. A
    folder, a link to a folder, a FIFO or device, a link to nothing or a loop, or non-UTF-8 text gives one
    message naming the file: exit 2, before anything is made. The writers (`_stamp_brief`, `keep_brief`)
    refuse a folder or FIFO with `RecordInTheWay` (exit 1, nothing bought), and always replace a link with
    a regular file.
  - **brief.md follows brief.key, always.** `_stamp_brief` keeps the pair in step:
    - after the conflict check (a refused run changes nothing), a changed stamp first removes a
      `brief.md` that is not this run's brief, then writes the stamp;
    - on every run with a brief, `brief.md` is kept right then, not after the whole script;
    - so a `brief.md`, when present, is the brief of the current stamp. This replaces "a brief left
      behind by an abandoned run" above, since such a brief is removed when the stamp changes;
    - a no-brief stamp leaves no `brief.md`.
  - **A stamped build never goes briefless silently. This amends scenario 8 on purpose.**
    - A run without `--brief` on a build whose `brief.key` holds a real key takes the kept brief, whether
      or not a script exists.
    - With no kept brief, it is refused (exit 2) before anything is made, `--estimate` included. It
      writes no run report, so run_report.md's Brief line stays as evidence. The message says "rerun with
      --brief <the topic's brief.md>"; only while no script exists does it add "or delete brief.key".
    - To write a script without a brief, delete the script files, `brief.key` and `brief.md`. The
      conflict refusal now lists all of them.
    - `none` means a build with no `brief.key` (builds from before briefs, or both files deleted by
      hand) or one stamped `none`.
  - **A `brief.md` with no `brief.key`** is refused whether or not a script exists; the code never makes
    one. There is one way out: check that run_report.md's Brief line shows the printed key, then restore
    the stamp with the printed command. "Delete brief.md" is not offered, because it dropped a real brief.
  - **The printed command** is quoted for a shell (`shlex.quote`, with the brief's path as a Python
    literal). It reads the brief as utf-8-sig, as `kept_brief` does, and is printed last, alone on its
    line, so a pasted line is exactly the command. No way out says to write into the odd file. A seed
    folder's odd `brief.key` says "re-review the chapters, then delete it and write the key into a new
    file".
  - **The other readers never raise or block.** `utils.kept_brief` returns None for an odd shape.
    `make_pilot` says "the pilot's brief.md or brief.key can't be read (…)". `metadata.brief_sources`
    prints one line.

**D24 — One lock file of exact versions, made with `pip freeze` on Linux / Python 3.11; `make
check` also checks the installed versions (P1-11; 2026-10-14).**
- `requirements.lock` pins all 68 packages of the environment the tests pass in, dev tools
  included. Installs use it. `requirements.txt` and `requirements-dev.txt` keep their ranges,
  for upgrading on purpose: install, run `make check`, regenerate.
- `tests/test_lock.py` fails when an installed version differs from its pin. A venv installed
  from the ranges, which today resolve 19 packages newer, goes red until it's reinstalled from
  the lock. That is the point: the SDK calls the tests mock are only known to work at the
  pinned versions.
- Platform-only extras outside the lock aren't checked: on macOS, Cython and pyobjc via
  screeninfo, and audioop-lts on Python 3.13+. So a Mac install doesn't fail for that reason;
  those extras simply float.
- Regenerate only on Linux / Python 3.11 from a clean venv. A lock frozen on macOS would pin
  macOS-only packages with no marker and break Linux installs. The lock header says so.
- **Not chosen:**
  - pip-tools or uv lock files with markers: a new tool for one file. Revisit if CI or a
    second platform needs them.

**D25 — Visual style presets: Kurzgesagt-inspired pictures, SleepOnPhysics voice (P3-2;
2026-10-14).** Pietro asked for his first film "in kurzgesagt style + others I said I like".
The only other style on record is SleepOnPhysics (CLAUDE.md), and CLAUDE.md's hard rule keeps
scripts calm. So only the look changes.

- **What `flat` is.** `--style flat` (or `VISUAL_STYLE=flat` in `.env`) gives flat vector
  pictures: rounded geometric shapes, soft gradients, deep navy with warm amber, coral and teal
  accents, a few soft stars.
  - It applies to the still and Veo prompt suffixes, the Manim palette and background, and the
    letterbox pad.
  - The Manim background `#162044` has BT.709 luma 32.5/255, against calm's 19.3, so QA's black
    detection is unaffected.
- **What every style shares.** Narration, pacing, music and the script prompts, so a reviewed
  script serves any style.
- **No studio name in prompts.** A test checks that no preset names a studio; only the traits
  are described.
- **Amendment (P3-5, 2026-10-25): descriptions are style-neutral.**
  - A still or Veo description names subject, composition, light and colour; the medium belongs
    to the style suffix. That is what lets one reviewed script serve every style.
  - `config.FLAT_PHOTO_CUES` holds words that pull toward a photograph in any style (blur, mist,
    lens, footage…).
  - `config.STYLE_MEDIUM_CUES` holds medium words (vector, painting, "drawn as"…).
  - test_topics keeps both out of every still and ai_video description in `topics/`; Manim is
    exempt.
  - Why not flat-vector wording, as P3-5 first asked: under calm, the default, it would pull
    pictures toward illustration. That is the same fault in the other direction (review W3).
  - The lists are a guard, not a proof. Review catches adjective uses of "flat" and the forms
    no list holds.
- **Calm is unchanged.** `calm` stays the default. Under it every prompt, clip argument and cache
  key is byte-identical to before (pinned by tests), so nothing paid is bought again.
- **Caching.** The suffix is part of every picture's cache key, review key and failures key. A
  flat run never reuses a calm still, clip or Manim render, or the reverse.
- **The build remembers its style** (`build/<slug>/style`, plus a `style` field in
  manifest.json).
  - A rerun without `--style` keeps it.
  - An explicit switch is allowed, but it is announced, because every picture is then bought
    again.
  - Every run and estimate prints the style.
  - This is the same per-run-flag versus per-topic-build problem D23 solved for briefs.
- **Not verified live:**
  - How the image model renders the suffix.
  - Twelve of the first film's 29 still and Veo descriptions carried photographic cues (blur,
    mist, depth of field), which could pull some pictures away from flat. P3-5 (2026-10-25)
    rewrote the 11 it found. The amendment below says how.
  - Check the first few flat stills before buying the rest (NEEDS_PIETRO). If the medium drifts,
    strengthen the flat suffix or give the still critic a flat-only line; calm's keys stay
    unchanged either way.
- **Not chosen:**
  - Kurzgesagt's lively, joke-dense narration: it conflicts with the calm rule and the channel's
    purpose.
  - A style-dependent writer: it would make the script differ per style and break the reviewed
    seed.

- **P1-20 amendment (2026-12-16): the style record's odd shapes.**
  - `_recorded_style` reads through `_read_record`. A folder, a FIFO, a link to nothing or a loop, or
    non-UTF-8 text is exit 2 with one line naming the file, before anything is made. Before this, a
    folder gave a traceback, a FIFO hung, and a link to nothing was silently "no record".
  - A link to a folder is named as one: "delete the link, not the folder".
  - `_record_style` replaces any link, even one whose target says the run's style, so a later change of
    the target can't switch this build. It never touches the target.
  - `_record_style` refuses a real folder or FIFO with `RecordInTheWay`.
  - A bad style record is still reported before a bad `ai_video` record.

**D26 — Ledger entries name their film and run; each run writes `run_report.md` (P2-3;
2026-10-14).** The first live run is where model names, response shapes and prices meet reality,
so every run leaves one file saying what happened, what it cost and what to look at next.

- **Attribution.** Inside `pipeline.main`, `ledger.attribute_to(slug)` adds `film` (the build
  folder name) and `run` (a random 12-hex id) to every entry. Worker threads only read these
  fields.
  - "This run" means the same `run`; "this film" means the same `film`.
  - Entries from before P2-3, and entries made outside a pipeline run (`make smoke`), count only
    in the ledger total. Every existing reader (`spent_eur`, the Veo cap, the budget check, the
    estimate) is unchanged.
  - A run id rather than a start time: entries are stamped to the second, so a time filter would
    claim a previous run's last entries. Two processes on one film also stay apart.
- **The report.** It is written in a `finally`, so a stopped run reports where and why.
  - It re-raises the original exception, and a failed report or a gone console never hides it.
  - It doesn't change exit codes: QA failure is still 1, usage errors 2.
  - It is built only from files already on disk plus in-memory timings: no paid call. Every field
    passes `utils.redact`.
  - The previous report is kept as `run_report.prev.md`.
- **Fallback reasons come only from what is recorded** (failures.json, the still review log).
  Transient errors and the Veo daily cap aren't recorded (D19), so the report says "no failure
  on file" rather than guessing.

**D27 — The last scene's clip has a longer tail, so the closing fade starts after the last word
(P2-7; 2026-10-14).**
- **The defect.** `FADE_OUT_S` (2.5 s) was longer than `TAIL_S` (1.4 s), so the fade to black
  began 1.08 s before the last narration ended. On a built film the picture was at luma 77.9 at
  the last word, against 126.2 when that narration began.
- **The fix.** The last scene's clip now has `FINAL_TAIL_S` = `FADE_OUT_S` + 1.0 = 3.5 s of tail
  (`assembly.scene_tail`), asserted `>= FADE_OUT_S` in config. The film gets about a second of
  stillness after the last word, then the same 2.5 s fade, which now starts 1.02 s after the
  last word.
- **No paid change.**
  - Visuals are still made for `LEAD_IN_S + narration + TAIL_S`, the last scene included.
  - The clip holds a Manim or Veo picture's last frame (`tpad`) for the extra 2.1 s, and a still
    simply drifts over the longer clip.
  - So no paid render's key depends on whether its scene is last. Appending a scene, or the first
    run after this change, buys nothing. D9 holds.
  - Only the last clip (free) changes; the other clips' keys are unchanged (18 names compared with
    HEAD).
- **QA.** The duration estimate adds the 2.1 s.
- **Not chosen:** `FADE_OUT_S <= TAIL_S`, because a 1.4 s fade is abrupt for a sleep film. The
  extra second of stillness is a pacing choice (D14); NEEDS_PIETRO has it.

**D28 — Each narration is levelled by one constant gain; a limiter joins only when that gain
would pass the true-peak ceiling (P2-6; 2026-10-14; amends D12's audio chain).**
- **The defect.** The scene clip's single-pass `loudnorm` (dynamic mode) played every
  narration's first second about 1.85 dB louder than the rest (up to 2.7 dB on synthetic
  speech). It left scenes between -15.8 and -18.5 LUFS. D12's chain
  `adelay → loudnorm → asetpts → apad/atrim` and its "first ~1.5 s +1 dB" note are replaced.
- **The fix.**
  - The scene's own audio (lead-in and tail included) is read with `ebur128=peak=true`.
  - `volume` applies `VOICE_LUFS` minus that reading.
  - If true peak plus gain passes `VOICE_TP_DBTP` (-2.0), an `alimiter` also runs.
  - The limiter runs in a 192 kHz copy, because at 48 kHz a burst overshot to -0.6 dBTP between
    samples. It uses `latency=1`, because without it the voice lands 239 samples late; lag and
    length were checked sample-exact (D12).
  - A make-up loop of at most 3 re-readings, capped at +3 dB, restores what the limiter takes.
    It can't oscillate: a limiter only takes level away, so each correction approaches from
    below.
  - Anything under -69 LUFS is left alone.
  - The tunables are in config.py.
- **Caching.** Readings are cached in `clips/level_<key>.json`. The key covers the narration's
  content, the filter chain and every levelling setting. The gain is part of the clip's
  arguments, so every clip is rebuilt once (free). Paid files keep their keys.
- **Not chosen:** two-pass `loudnorm` with `linear=true`. It silently fell back to dynamic mode in
  the hard case (back to +2.6 dB) and on a steady tone, because it reads `measured_LRA=0` as "not
  measured".
- **Evidence:** a tone, pink noise, three synthetic voices (flite) and three hard cases.
  - First-second excess is now +0.00 to +0.29 dB; the larger values are the limiter acting at
    bursts.
  - Scenes measure -18.0 to -18.2 LUFS. On a 6-scene film every clip is at -18.0 (before: -15.8
    to -17.6). QA still passes.
  - Time: about −0.6 s per scene without the limiter, and up to +1.4 s with it, on the first
    build only.
- **Not verified, and still open:**
  - Real ElevenLabs speech. The limiter's attack and release are FFmpeg's defaults.
  - Closed by D32 (P2-8): the first narration's first second went from +1.89 to 0.00 dB.

**D29 — The thumbnail: one picture from the image model, the title drawn by us, a frame as the
fallback; two deliberate exceptions to D10 and D16 (P2-2; 2026-10-14).**
- **What.**
  - Between metadata and QA, a `thumbnail` stage writes `build/<slug>/thumbnail.jpg`: 1280×720
    JPEG under YouTube's 2 MB limit, using a quality ladder.
  - `metadata.json` names it only while it matches the current title and picture. A failed
    redraw removes the stale file and the entry, so an upload can't ship an old title.
  - It costs at most one image per film, shown as its own `thumbnail` line in `--estimate`. The
    stamp is checked before anything is bought, so a rerun with a fresh thumbnail buys nothing.
  - The run report says what the picture came from, and why it fell back if it did.
- **The picture.**
  - It goes through `image_agent.render_still`: same model, 16:9 request, budget reservation,
    ledger entry (attributed per D26), failures.json and content-key cache.
  - Prompt: the first still scene's description (else the first Veo scene's; never a still the
    critic rejected for good), then a composition note ("No text", empty space on the left ~45%
    for the title), then the active style's still suffix.
  - The style is in the picture's key and in the jpg's stamp, so a thumbnail is never reused
    across styles.
  - Not chosen:
    - a chapter summary as the subject: abstract prose invites diagrams or lettering;
    - naming the title in the prompt: the model might draw it.
- **Exception to D16 (every still is reviewed).** The thumbnail's picture is not sent to the still
  critic. It is only a background behind our own title, and a review would add a call and up to
  two retries.
  - The risk this leaves: stray letters, D16's main catch, on the picture viewers see most.
  - Mitigation: the prompt says "No text", and Pietro looks at the first real thumbnail
    (NEEDS_PIETRO). If letters appear, add the critic for this one picture.
- **Exception to D10 (the fallback chain never swallows `BudgetExceeded`).** A spent budget during
  the thumbnail falls back to a free frame instead of stopping the run. That holds only because
  nothing paid runs after the thumbnail (QA calls no provider) and the film is already made:
  stopping would only lose QA. A stop or Ctrl-C (`ledger.stopping`/`interrupted`) still stops.
  The `BudgetExceeded` docstring names this exception.
- **The title.**
  - Drawn with Pillow's bundled font (`load_default(size=)`), pinned by the lock, so no system
    font path is needed.
  - It goes in the left 46% of the frame, not a third, because a third would make it too small.
  - A title with ": " and text on both sides is split into a headline (at most 2 lines, as large
    as fits) and a subtitle (0.5×, at most 2 lines, slightly dimmer).
  - Other titles get up to 3 lines. Sizes shrink to 30 px, then the text is cut with "…".
  - Characters the font lacks get plain stand-ins (− → -, π → pi), and any dropped character is
    logged.
  - The dark scrim is opaque across the title column, so the title stays readable on bright
    pictures.
- **Caching.** `thumbnail.jpg` has a stamp covering the title, picture, style and layout settings.
  - A rerun leaves it alone, and a new title redraws it for free.
  - A hand-made replacement survives only while those inputs stay the same; changing any of them
    redraws over it.
- **Not verified live:** whether the model honours the composition note and draws no text.

**D30 — Keep the genai Client alive for the whole call; fake the transport, not only the factory
(P0-8; 2026-10-25).**
- **The bug.** With google-genai 2.25.0, a `genai.Client` used inline
  (`google_client.make().models.generate_content(...)`) is collected as soon as `.models` is
  read.
  - Its `__del__` (client.py:663) calls `close()`, which closes the SDK's own httpx client
    (_api_client.py:2499).
  - The request then fails before it is sent: "Cannot send a request, as the client has been
    closed".
  - `image_agent._buy` had this form since P0-6. On a real run, every still would have fallen
    back to Manim (D7) and the thumbnail to a frame. No money is lost, but every picture is, as
    in D13.
- **The rule.**
  - Always `client = google_client.make()`, then `client.models...`.
  - `tests/test_genai_lifetime.py` enforces it with an AST scan that resolves the factory by its
    import, over `agents/`, `scripts/` and the root modules, with a self-test.
  - Known limit: an attribute read on a Client held only by a function's local variable.
- **Why no test caught it.** Every test replaced `make()`, or gave the SDK an httpx client of its
  own, which `close()` leaves alone.
- **The rule for tests:** for at least one path per provider, fake the transport below the SDK
  (`httpx.HTTPTransport.handle_request`), not only the factory, under a socket guard. P3-10's
  contract fixtures and P3-12's fake-provider run generalise this.
- **Not chosen:** pinning the Client on its API client. That would rely on a private SDK
  attribute.

**D31 — `scripts/preflight.py`: find the problem before the money (P3-6; 2026-10-25).**
- **Free probes:**
  - hosts;
  - the Claude model;
  - ElevenLabs models, voice and subscription;
  - Google `models.get` for the image and Veo models;
  - FFmpeg filters and libx264, parsed from stdout, because `ffmpeg -h filter=X` exits 0 for an
    unknown filter;
  - `manim --version`;
  - free disk (at least 5 GB).
- **Paid probes.** Without flags, exactly one paid call: a 16-token forced-tool Claude call
  through `llm._create` and the ledger (about €0.0003).
  - `--image` (about €0.06) and `--tts-sample` (about €0.013, cached by text) are the only other
    paid probes. The prices in `--help` come from the ledger's own functions.
  - Nothing retries. A budget refusal is a FAIL, not a crash.
- **What it writes:** only the ledger and `build/preflight/`.
- **Results:**
  - a model 404 skips the paid Claude call;
  - any ElevenLabs tier starting with "free", or none named, is a WARN;
  - a 401 that says the key lacks a permission gets its own text ("TTS may still work");
  - a pace outside 100–160 wpm is a WARN (D21).
- **Redact, then cut.** Error text is `redact(text)[:N]`, never the reverse. A key that straddles
  a cut is no longer whole, so `redact()` misses it and its first characters print.
  - The same fix was made at voice.py:55 and :61.
  - The remaining sites are P1-16.
- **It needs D30.** `--image` goes through `image_agent._buy`, so P3-6 lands with or after P0-8.

- **P1-16 note (2026-12-17): redact, then cut, enforced.** Every cut of text that may carry a provider error
  or subprocess output is `redact(...)` first: the six former cut-then-redact sites (pipeline's three visual
  fallbacks, the retry line, manim's retime and fix prompts) and `utils.run`'s stderr tail.
  - `tests/test_redact_cuts.py` holds an AST tripwire over the product code. It flags a slice of `str(...)`,
    `repr(...)` or `.text`, and precision truncation (f-string `.N`, `%.Ns`, `{:.N}`, `textwrap.shorten`).
    A `# redact-ok: <reason>` comment (at least 8 characters, with a letter) allows a line.
  - The tripwire's documented misses (a variable, `.args`, method chains, `.stderr`, other sliced calls) are
    covered by leak tests per site, run with fake keys.
  - Remaining gaps, none reachable today, are BACKLOG P1-25.

- **P1-25 note (2026-12-30): no key on stderr from an uncaught error.**
  - Every entry point (pipeline.py, qa.py, scripts/preflight.py, scripts/make_pilot.py) calls
    `utils.install_redacting_excepthook()` in its `__main__` block, never inside `main()`. Tests run
    `main()` in-process, and pytest owns `threading.excepthook`.
  - It sets `sys.excepthook`, `threading.excepthook` and `sys.unraisablehook`. Each one formats, redacts
    and writes, and never raises: if redaction fails, it writes only the exception's type name.
  - Exit statuses are unchanged: 1; SIGINT; 130 inside make_pilot's try.
  - `redact` also masks a key of 8 or more characters broken by white space or a literal `\n`, `\r` or
    `\t`: `(?:\s|\\[nrt])*` between its characters, applied after the exact replace.
  - Known misses, none reachable today:
    - a double-escaped `\\n`, quote-wrapped reprs, ANSI codes;
    - `warnings`, logging's lastResort handler and `SystemExit("text")` (BACKLOG P1-26);
    - errors raised at import time.
  - scripts/bench_stills.py is left out on purpose: it is a dev bench that makes no paid calls.

**D32 — The master is one constant gain, read first (P2-8, P2-9; 2026-11-21).**
- **Reading.** The pre-master mix is read with `METER` (`ebur128=peak=true`). That is the same
  graph QA renders with `master=False`.
- **Gain.** One `volume` gain brings it to `TARGET_LUFS`. A 192 kHz `alimiter` (`latency=1`) joins
  only when the gain would pass the reduced ceiling (D15). It uses the capped make-up loop
  `_level_decision`, shared with the voice (D28). Then the cut to the sample (D12).
- **Caching.** `master_level.json` in the build root holds the reading and its own key: the
  narrated and bed hashes, the pre-master graph, the master chain, the meter and the settings.
  - A missing, damaged or foreign file is read again, once, for free, and never causes a remux.
  - `mix_key` covers inputs and settings, but not the gain. A changed `TARGET_LUFS` or margin
    remixes the film, for free.
- **D9.** No paid cache key changes; clip and level-file names are pinned against the base.
- **Evidence.**
  - First second: +1.89 → 0.00 dB.
  - The burst films pass QA with `TARGET_LUFS` unchanged.
  - This is a redo of the accepted 2026-10-26 work, which was lost in a container replacement
    (AGENT_LEDGER A8).
- **Not chosen:** a lower `TARGET_LUFS`; two-pass `loudnorm` (D28).
- **For P2-5:** keep `master_level.json`.

**D33 — Live responses are recorded, redacted, only on request (P3-10; 2026-12-16).**
- **What.** With `RECORD_LIVE=1` (default off), every response of the three HTTP stacks is saved as
  one JSON file, `BUILD_DIR/recorded/<provider>/<UTC stamp>-<pid>-<counter>-<token>-<method>-<slug>.json`.
  `tests/test_contract.py` replays hand-picked copies from `tests/fixtures/live/<provider>/` through
  the real parsing code, below the SDKs (D30), and skips when there are none.
- **Hooks, one per stack; recording off builds exactly what base built.**
  - Anthropic: `llm.make_client` gives the SDK a `DefaultHttpxClient` with `event_hooks` (it keeps
    the SDK's timeouts, limits and redirects). Preflight's client now comes from `make_client`.
  - Google: `HttpOptions(client_args={"event_hooks": …})`, never `httpx_client`. Measured on
    google-genai 2.25.0: retry and the timeout survive a caller's `httpx_client`, but
    `follow_redirects=True` and `close()` do not; a redirecting Veo download then raised APIError 302
    after the clip was paid for.
  - ElevenLabs: `requests.*(…, **recorder.requests_kwargs("elevenlabs"))`, `{}` when off.
    Preflight's host probes are not hooked.
- **The hook never changes the call.** It reads the body first, outside any `try`, so a read
  timeout reaches the SDK's retry unchanged. Everything after is inside `except Exception`: one
  printed line (the exception type only) and the call goes on. Ctrl-C is never caught. No request,
  retry, paid call or cache key is added or changed (D9, D10, D11).
- **Redaction, two layers.**
  - Structural: no request header; a response-header allowlist; URL query values redacted except
    `alt` and `output_format`; the voice ID becomes `<voice_id>`; a host that is not the provider's
    API host keeps no path (a signed download URL can carry a token there); the slug is built from
    the redacted URL; binary bodies and long base64 strings become stubs (sha256, length, a 32-byte
    head, blanked when the body holds a secret).
  - Value scan: each configured secret (read from `config` at write time, never logged), stripped,
    JSON-escaped, URL-encoded, and base64 at three alignments in both alphabets. A secret still found
    once line breaks are removed (MIME-wrapped base64) means nothing is saved.
- **Never replaced, never half.** A recording is written to a temp name that does not end in
  `.json`, then hard-linked into place (`os.link` fails if the name is taken: the next counter is
  tried, five attempts in all). No `os.replace`, no fallback: a disk without hard links gets the one
  failure line. A killed write leaves only a `.partial` file, which every listing ignores.
- **Off in `make check`.** conftest forces `config.RECORD_LIVE = False` per test and, only if
  `llm._client` was built hooked at import, swaps in one plain client. It sets nothing at import, so
  `RECORD_LIVE=1 make smoke` still records. Tests never put a real configured value into an
  assertion's message, and their subprocesses get dummy keys only.
- **Making fixtures.** `RECORD_LIVE=1` on the first preflight, voice sample and smoke (PLAN's resume
  protocol): a second smoke re-buys everything. Veo is recorded only by a paid Veo run made anyway.
  Every fixture is read by hand before it is committed.
- **Not chosen:** `httpx_client=` for Google (above); `utils.atomic_output` for recordings (it
  replaces, and its temp name ends in `.json`); turning recording off at conftest import.

**D34 — A run in progress holds a locked marker; the pilot tool copies only a finished pilot (P3-7;
2026-12-16).**
- **The marker.** Each run writes `build/<slug>/running/<run_id>.json` before anything is made
  (`run_report.mark_running`): an O_EXCL `.partial-<pid>` file with O_CLOEXEC (never inherited by
  FFmpeg, Manim or any child), locked with `fcntl.flock(LOCK_EX)` (never `lockf` or fcntl record
  locks), written, fsynced, then `os.replace`d. The final name never exists unlocked. The descriptor
  is held for the whole run; the content `{pid, started, run}` is information only.
- **The end of a run.** After `run_report.md` is written (`Run.write` returns True) the run unlinks
  its own marker, then closes the descriptor. If the report was not written it closes the descriptor
  and leaves the file. A failed unlink is reported and never hides the run's own error (D26). A
  `running` that is not a writable folder is a usage error (exit 2) before anything is made.
- **The reader.** Only `scripts/make_pilot.py copy`. It lstats each `*.json` (not `.partial-`) and
  refuses by name anything that is not a plain file; opens with O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC
  and tries `flock(LOCK_SH|LOCK_NB)`: held → a run is going (refuse); free → that run was stopped
  (SIGKILL, SIGTERM, SIGHUP, power loss, or no report written; refuse with the rerun command); OSError
  → the disk cannot lock (refuse, naming the file). A run going wins over a stopped one in the
  message; a marker vanishing after the listing was a run that ended. A shared lock, so two copies of
  one stopped run don't take each other for a run.
- **Superseded, never swept.** A stopped or unknown marker is superseded when `run_report.md` says
  finished (or finished, QA failed) and its mtime is strictly newer than the marker's; copy names it
  as safe to delete and goes on. Nobody deletes markers: they are the evidence a run was stopped.
- **The rest of the gate.** The report's outcome, then script.json no newer than the report, then no
  unfinished or unreadable review log of the current script. Copy records the marker names and the
  report's mtime before the gate; any change after the walk gives NOT COMPLETE (exit 1) and no film
  command. Every printed rerun carries `--no-ai-video`; without script.json it is the seed form
  (`config.SEED_FILE`, D23), so a rerun never plans a new script.
- **Copy itself** (P3-7): every refusal before any write; the pilot's style recorded in the film via
  `put_new`; files hard-linked under a `.partial-` name and never replaced (no fallback; a disk
  without hard links is refused); review logs last, each read once and carried only with its
  picture; `visuals/manim_media/`, clips, manifests, failures.json and script files never carried.
- **Cost and caches.** Free. The marker is not a cache key, never carried to a film, never read by
  `--estimate` (D9).
- **Known limit.** On a disk without locks, a run that overlaps a later run that finishes is
  superseded while it still runs; the files stay whole.
- **Not verified.** macOS was not run; BSD `flock` semantics were relied on.
- **Not chosen:** pid liveness (reuse, OverflowError); one last-writer-wins marker (two runs of one
  build); `lockf`; a sweep of stale markers by the next run; inferring "finished" from manifest.json
  or the thumbnail stage (they passed during a rerun and during the thumbnail stage).

- **P1-20 amendment (2026-12-16).** `scripts/make_pilot.py`'s `read_text_file` is `utils.read_regular_text`:
  - a non-blocking open, with the type decided on the descriptor;
  - None for any non-regular file (a FIFO, a device, a folder), and for a regular file swapped for a FIFO
    after a check, so `copy` never hangs;
  - its callers' one-line refusals are unchanged.

  It never uses `pipeline._read_record`: this tool's main catches only `Refusal`.

**D35 — The build records whether Veo is allowed (P3-9; 2026-12-16).**
- **What.** `build/<slug>/ai_video` holds `on` or `off` and a newline. Each run and each estimate
  decides: `--ai-video` / `--no-ai-video` (mutually exclusive) > the record > on (the default, unchanged).
  It prints `• ai video: <choice> (<source>)`; when a flag changes a recorded choice, a switch line
  ("this run turns it …", or "would turn" under `--estimate`); with the choice on and no
  `GOOGLE_API_KEY`, that Veo and still scenes use Manim.
- **When it is written.** Only by `_record_veo`, atomically (`_write_text`), inside `recording`, before
  the script stage and before the style record (so a failed style write cannot cost the Veo choice),
  and only when the run is not refused for a brief conflict (D25's guard). Only `off`, or `on` typed as
  `--ai-video`, is written, and only when it differs from the record. A run that is on by default
  writes nothing, so a later change of the default (PLAN decision 3) reaches old builds. The record
  holds the choice, never whether a key exists.
- **When the write fails.** The run stops with `RecordNotSaved` (an OSError): exit 1, one stderr line,
  no traceback. The line says the choice was NOT saved, the flag to rerun with, what the build still
  says if it had a record, and the file and error. Nothing has been bought at that point. Only this
  error is caught; any other OSError keeps its traceback.
- **When it is not written.** `--estimate` never writes it; a refused run does not either (spec P3-9
  scenario 7: a refused run changes nothing, so a later rerun is a fresh command). Each still prints the
  choice it would use. A record that is not `on`/`off` (after `.strip()`), unreadable, or a folder is a
  usage error (exit 2) before anything is made; nothing hand-edited is read as `on`.
- **Off is sticky, cache included.** Under off even a cached Veo clip is skipped and a still is bought
  (D20; `make_visual`); the record keeps that on every rerun until `--ai-video`. Cached clips are never
  deleted.
- **Report.** `run_report.md` names the reason: `--no-ai-video`, "recorded in the build", and/or "no
  GOOGLE_API_KEY". Its header adds "(rerun with --ai-video to allow it)" only when a key is set; the
  Next steps line names `--ai-video`, plus the key when it is missing.
- **Pilot tool (D34).** `copy` does not carry the record; the printed film command carries
  `--no-ai-video`, and the film's first run records it.
- **Cost and caches.** Free. No paid cache key depends on the record (D9).
- **Known limits.** A record that could not be written is lost: a later run with no flag is on by
  default (the failed run's message names the flag to retype). A run reads the record once, at start,
  so a concurrent run of the same build that records off does not stop an earlier run that started on.
  A link is replaced by a regular file whenever a choice is written (`off`, or `--ai-video`). A
  default-on run and `--estimate` write nothing, so until the first such write a hand-made link is read
  through and its target decides (P1-20).
- **Not chosen:** recording a default-on run (it would freeze today's default into every build);
  refusing a no-flag run on a build with no record (it would break the default for builds made before
  P3-9); carrying the record in `copy` (the printed flag is explicit); recording key availability.

- **P1-20 amendment (2026-12-16): the ai_video record's odd shapes.**
  - The same reading rule applies. A link to nothing, a loop, a link to a folder, a FIFO or non-UTF-8
    text is exit 2 with one line, also under `--estimate`. A link to nothing used to count as no record,
    so the default (on) applied and Veo could be bought.
  - The refusal, and the message for a value that is not `on`/`off`, say what deleting does: "delete
    it, then write `off` (or `on`) into a new file at <path>: a build with no record is on by default
    and may buy Veo clips". They never say to write into the odd file: on a FIFO that blocks, and
    through a link it writes outside the build. "No record = on by default" is unchanged, and pinned.
  - `_record_veo` always replaces a link when it writes a choice, so a later change of the link's target
    can't change this build's choice (review C1). The `RecordNotSaved` message still names what a
    readable link says.
  - `RecordInTheWay` (a real folder or FIFO at the name: exit 1, nothing bought) is a ValueError and
    never an OSError, because `_record_veo` turns its own OSError into `RecordNotSaved` ("NOT saved"),
    which would be false here.
  - The run report's Ctrl-C step names the abandoned-Veo-job clause only when Veo was allowed in that
    run.

**D36 — The run report shows the levelling, the still attempts, the QA margins and the estimate (P3-8;
2026-12-16).**
- **Levels.**
  - `assembly.level_observer` (kind "voice"/"master", scene id, decision) is called on the fresh and
    the kept path of `voice_gain` and `master_level`. `recording` sets it and clears it in `finally`;
    assembly never imports run_report.
  - An observer's `Exception` is ignored. Ctrl-C and SystemExit pass through.
  - `scene_id` never enters a key, a filter or a name (D9; probed byte-identical to the base).
  - Levels are keyed by scene id, because two scenes can share one narration file.
  - The Audio section shows only when "scene clips" finished.
  - The boost is `gain_db − round(VOICE_LUFS − measured, 2)`, against the `LEVEL_MAX_BOOST_DB` cap.
  - Off target is `_miss > LEVEL_MAX_ERR_LU`. A narration that is not limited is taken as on target.
  - A silent narration (measured ≤ `SILENT_LUFS`, left alone by `_level_decision`) is listed on its own
    "Silent (left as is)" line, never as off target.
  - The master figures come only from the hook, never from a possibly stale file.
- **Stills.** Only manifest rows that carry `still_review` count, each log once. "Attempt i" is the
  1-based position of the attempt whose `still` equals `accepted`. The counts come from the decision
  logs, which may hold earlier runs' attempts, and the report says so. An unreadable log is named and
  left out of the count.
- **QA.**
  - `check` gains `limit` and `margin` in the check's own unit:
    - duration in % (`(QA_DURATION_TOL − |ratio−1|)·100`);
    - loudness in LU;
    - true peak in dB (its `limit` is a ceiling; the others are widths);
    - ducking in dB, from the unrounded depth.
  - The margin is absent when the value is None or not finite, and qa.json writes non-finite numbers as
    null (strict JSON; no code reads qa.json).
  - `passed` is unchanged. The sign shown follows `passed`, never the rounding.
  - "Closest to its limit" names a failed check first, then the smallest margin ÷ scale (duration
    QA_DURATION_TOL·100, loudness QA_LOUDNESS_TOL_LU, ducking QA_MIN_DUCKING_DB, true peak 1 dB).
- **Estimate.**
  - Inside `recording`, before the script stage, `_record_veo` and `seed_script`, every real run calls
    `estimate_cost` (typical and worst) with `--estimate`'s arguments. It is free and writes nothing
    (D34, D35); about 2 s on a 100-scene cached build.
  - An `Exception` gives "unavailable (<Class>)"; a stop gives "not made (stopped)".
  - The line shows the estimate against this run's ledger, never "−0%".
  - Providers are mapped claude→anthropic, elevenlabs→elevenlabs and images/veo/thumbnail→google. A
    provider is listed when its ledger differs from the estimate by more than €0.05.
- **Cost and caches.** Free. No cache key, record or paid file changes (D9).
- **Not chosen:**
  - reading `level_*.json` or `master_level.json` for the report (stale; shared between scenes);
  - keying levels by narration name;
  - a hook in pipeline;
  - the margin's sign taken from its rounded value;
  - an estimate failure as the run's own error (D26).

**D37 — Offline tests run under a socket backstop; the genai scanner follows imports and aliases (P1-15,
P1-18; 2026-12-30).**
- **Where it lives.** The autouse `offline` fixture (tests/conftest.py) patches these for every offline
  test; live-marked tests are exempt:
  - `socket.socket.connect`, `connect_ex`, `sendto` and `sendmsg`;
  - `socket.getaddrinfo`.

  Only a loopback IP literal, `localhost` or AF_UNIX passes. A name is never let through because it failed
  to parse.
- **The proxy.** This container's `HTTPS_PROXY` is a loopback address, so "loopback is fine" alone would
  let real requests out. The loopback ports of the configured proxies (`HTTP(S)_PROXY`, `ALL_PROXY`, either
  case) are refused on any loopback address, and the variables are removed for the test (socks defaults
  to port 1080).
- **One record.** Every refusal raises `SocketOpened` (a BaseException) and goes into one record of
  `(nodeid, kind, target, in_thread)`.
  - Teardown fails the test while the record is non-empty, so a swallowed refusal still fails.
  - A refusal left by a thread fails the next test at setup, names the test that was running, and is then
    cleared.
  - A refusal from a thread other than the main one is worded "<test>, or a thread an earlier test left
    running".
- **The guards share it.** `no_network`, `ctl.sockets` and `world.sockets` are this record. A test takes
  its expected refusals out with `expect_socket_refusals()`, never by switching the guard off.
- **Known limits:**
  - subprocesses;
  - module- and session-scoped fixtures, which run before `offline`;
  - the gap between tests once the patches are undone, and live tests;
  - `gethostbyname`, `getfqdn` and `_socket.socket` used directly;
  - loopback services other than the env proxy.
- **The scanner.** It finds the factory by import, at any relative level and through
  `google.genai.client`. It follows simple-name aliases, module aliases and `functools.partial`, and it
  flags `getattr(<factory call>, …)`.
  - An over-match is a false alarm, never a miss.
  - Its documented misses: a dict of factories, `attrgetter`, annotated, lambda and tuple aliases, a
    class attribute, `importlib`.
- **Not chosen:**
  - matching the proxy by host and port;
  - a guard that disables itself;
  - a /proc snapshot of every loopback listener (Linux-only; Pietro runs macOS);
  - scanning tests/ (four inline uses there are harmless with the fakes below the SDK).
