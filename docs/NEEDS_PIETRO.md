# Needs Pietro

Decisions and access only you can give. Newest at the bottom. Each: what, why, what was
tried, what I'd recommend.

## 2026-09-27 — Veo alone costs more than the default budget (money decision)
**What:** decide whether films use Veo by default, and what `BUDGET_EUR` should be.
**Why:** `python pipeline.py "<topic>" --minutes 15 --estimate` (P0-2) projects ~€2.06
without Google keys and ~€16.87 with them. Veo accounts for €14.72 of that: 5 chapters × one
8 s clip × $0.40/s. The default `BUDGET_EUR` is €10 *in total across runs*, so one full film
with Veo would stop partway. Prices are estimates from secondary sources, not verified.
**Tried:** nothing to try; this is a cost/taste call.
**Recommend:** make `--no-ai-video` the default until you've seen whether Veo shots are worth
~€3 each for sleep content (stills already drift slowly), and keep €10 as the cap for the
first live test runs. The cap is cumulative, so if you want Veo, raise `BUDGET_EUR` by
about €20 for each Veo film you plan.
**Update (foundation check, same day):** the numbers above predate the Veo daily cap (P0-7).
With it, `--estimate` for a 15-min film with Google now says €8.85 typical (Veo €5.89 for
2 clips; the other Veo scenes get stills) and €15.16 worst case; without Veo, €2.06. So one
film fits the €10 budget in the typical case but may not in the worst, and a second film
would not. The decision is unchanged; the "about €20 per Veo film" becomes about €9–15.
**Update 2026-09-29 (D20):** see the entry "Veo 3.1 or Veo 3.1 Lite" at the end: Lite would
bring the same film to €4.14 typical and €10.45 worst case.

## 2026-09-27 — Lock the spend ledger against the agent (permissions: yours to change)
**What:** two optional hardening changes that only you should make, because they change
the agent's own rules and permissions.
**Why:** the P0-2 review pointed out that `.claude/settings.json` allows `Edit`/`Write` on
every file, including `build/ledger.jsonl` and `.env`. An unattended agent could (by mistake)
reset its own budget. The code now anchors the ledger to the project folder and the README
says only you raise the budget, but nothing technically stops a file edit.
**Tried:** nothing; I don't edit CLAUDE.md or permission settings myself.
**Recommend:** (1) add to `.claude/settings.json` → `permissions.deny`:
`"Edit(./build/ledger.jsonl)"`, `"Write(./build/ledger.jsonl)"`, `"Edit(./.env)"`,
`"Write(./.env)"`; (2) add to CLAUDE.md's hard rules: "Never edit, move or delete
`build/ledger.jsonl`, and never set or raise `BUDGET_EUR`."

## 2026-09-27 — API keys (and network access) for the live smoke test, P0-3
**What:** `ANTHROPIC_API_KEY`, `ELEVENLABS_API_KEY`, `ELEVENLABS_VOICE_ID` (a calm voice from
the ElevenLabs Voice Library) and `GOOGLE_API_KEY` (Gemini API).
**Why:** P0-3 must confirm live, once: the Claude model name is accepted, ElevenLabs accepts
`speed` in voice_settings, and the image model works (P0-6: Imagen 4 appears to be retired;
see BACKLOG). None of the four variables is set here and there is no `.env`.
**Tried:** checked presence only (never printed). `tests/test_live.py` is written and skips
until the keys exist.
**Recommend:** P0-6 is done (stills now use the Gemini image model; the old Imagen call
could never succeed with google-genai 2.25), so the one smoke run is now worth doing. It
also checks the new default model names, which are unverified. On your machine: `cp .env.example .env`, fill it in, then `make smoke` once
(expected cost well under €1; `--estimate` shows it). If you want this cloud session to run it
instead: add the four as environment variables in the cloud environment's settings (environment
menu in the session title bar → Edit), and allow network access to `api.anthropic.com`,
`api.elevenlabs.io` and `generativelanguage.googleapis.com` (this environment's proxy
already refused `elevenlabs.io` and `ai.google.dev`). A new session picks the variables up.

## 2026-09-27 — Is the new Veo model name right? (money: ~€3 to find out)
**What:** whether to spend one Veo clip (~€3, one of the 2 allowed per day) to verify
`VEO_MODEL` (`veo-3.1-generate-preview`, from secondary sources).
**Why:** `make smoke` runs without Veo, so a wrong Veo name would only show as every Veo
scene quietly becoming a still.
**Tried:** wrote `test_veo_model_makes_one_clip`, marked `live_veo`. It isn't in `make check`.
**Correction 2026-09-29:** I wrote here that it wasn't in `make smoke` either. That was wrong:
it sat in `tests/test_live.py`, whose module-wide `live` mark made `make smoke` select it (one
Veo clip, ~€3). Found by the P1-13 review; it now lives in `tests/test_live_optin.py`, and an
offline test checks that `make smoke` selects neither opt-in check.
**Recommend:** only if you want Veo in films at all (see the first entry): after `make smoke`
passes, run `pytest -m live_veo tests/test_live_optin.py` once.
**Update 2026-09-29 (D20):** the same check verifies whichever `VEO_MODEL` is set: about €3
with Veo 3.1, about €0.60 with Lite. It now also checks that the clip comes back at 1080p.

## 2026-09-27 — FYI: pauses between narrations are longer (taste; change if you like)
**What:** `LEAD_IN_S` 0.6 → 1.4 s and `TAIL_S` 1.8 → 1.4 s in `config.py` (P1-1, D14).
**Why:** the new QA check found every narration started halfway through a crossfade, so its
first words were faded in while the picture was still dissolving. The crossfade now sits in
silence on both sides. Side effects: 1.6 s between narrations instead of 1.2 s, and each
scene 0.4 s longer (a 15-min film has ~31 scenes, so about +13 s). Changing these values later
re-renders every Manim scene (their target length is part of the cache key: a Claude call each).
**Tried:** kept the gentle 1.2 s crossfade and split the extra silence evenly.
**Recommend:** keep it unless the pauses feel too long. Other values work as long as
`XFADE_S` stays below both, and the pause between narrations (`LEAD_IN_S + TAIL_S − XFADE_S`)
stays at least 1.2 s so the ducked music audibly comes back (config asserts both); a shorter
crossfade (e.g. 0.6 s) would keep the old length but dissolve faster.

## 2026-09-27 — FYI: YouTube description text (taste; change if you like)
**What:** every `metadata.json` description starts with `YOUTUBE_DESCRIPTION` in `config.py`,
currently "A calm, slow science documentary to relax or fall asleep to.", followed by the
chapter timestamps (P1-4).
**Why:** a placeholder I chose; the channel's voice is yours.
**Recommend:** replace it with your channel's standard text (and any music credits your
licences require). Keep it under YouTube's 5,000 bytes; the pipeline refuses longer.

## 2026-09-27 — Look: does the still drift stutter? (P1-10; taste vs render time)
**What:** a still's slow drift doesn't glide. zoompan places the picture on the chroma grid of
its 3× upscale (steps of 2 px there), so on a pan it stands still on 57% of frames and jumps
0.73 px on the rest, and a push-in moves back and forth (measured frame by frame, D18). This has been
so since the start; P1-6 didn't change it. FFmpeg's `perspective` filter glides (jitter
0.02–0.05 px vs 0.47–0.68) and is at least as sharp, but costs render time: its clip is about
twice as slow and the film encodes it more slowly, together +0.6–0.8 s per second of still
scene, roughly +6–8 min per 15-min film (estimate, assuming ~10 min of still scenes). Two cheaper
middle ways each give something up: `perspective` with linear interpolation (+4–5 min) glides
but is measurably softer (detail −10 to −22%); zoompan in yuv444p (+3–5 min) only halves the jumps (jitter 0.20–0.29).
**Why it needs you:** the jumps are under a pixel; whether they show on a real screen needs
eyes. I can measure motion but not watch it.
**Tried:** measured them (D18). `.venv/bin/python scripts/bench_stills.py --compare IMAGE`
renders a pan and a push-in of your image both ways in about two minutes and prints the four
files (their sound is a test tone: mute it).
**Recommend:** run it on one of your stills (e.g. `build/<slug>/visuals/still_*.png`) and watch
the films in pairs, full-screen, on your largest display. If you see a difference, say so and I'll do
P1-10; if not, nothing to do.

## 2026-09-27 — Music you have the rights to (licensing; blocks publishing)
**What:** soft instrumental tracks for `music/`, which is empty.
**Why:** with no tracks, every film gets a synthetic placeholder pad ("don't publish with it").
Which music the channel may use is a licensing decision.
**Tried:** checked `music/` (only `.gitkeep`). The bed builder loops and crossfades whatever is
there, so a few tracks of a few minutes each are enough.
**Recommend:** 3–6 calm instrumental tracks you hold a licence for (wav/mp3/flac/ogg/m4a),
with their credits added to the YouTube description text if the licence asks for it.

## 2026-09-27 — Run the Python tests in CI? (repo settings: yours to change)
**What:** add an `edu_video` job to `.github/workflows/ci.yml`: install ffmpeg and
`requirements.lock` (P1-11; it replaces `requirements-dev.txt` here), then run `make check` (about 4 minutes).
**Why:** PR #3's CI runs only the Next.js jobs, so none of edu_video's 134 tests run outside
the agent's own `make check`. A regression pushed by mistake would go unnoticed.
**Tried:** nothing; the workflow is shared with the Next.js app, so I haven't touched it.
**Recommend:** yes, and I'll write it if you say so (with the lock file from P1-11, so CI
installs the tested versions).
**Update 2026-09-30:** edu_video now has its own repository, which has no CI at all. The
workflow would no longer be shared with the Next.js app, so adding it is low-risk.

## 2026-09-29 — Veo 3.1 or Veo 3.1 Lite? (taste + money)
(I first read your "Veo 4" as Google's video model; you meant ElevenLabs' Eleven v4, see the
next entry. This one still holds.)
**What:** which Veo model films use by default.
**Why:** no Veo 4 was found: not in Google's latest SDK (2.25.0, released a week ago), and not
announced according to several secondary sources (Google's pages are blocked from this
sandbox). The options on the Gemini API are Veo 3.1 (the default, the full model) and Veo 3.1
Lite (the cheapest tier), with prices from secondary sources:

| | per 8 s clip | 15-min film, typical / worst (`--estimate`) |
|---|---|---|
| Veo 3.1 (default) | ~€2.94 | €8.85 / €15.16 |
| Veo 3.1 Lite | ~€0.59 | €4.14 / €10.45 |

Both are over the €10 budget in the worst case. Nobody has seen a Lite clip.
**Tried:** checked the SDK's code and tests for model names and options (D20), and made Lite
a one-line switch (priced, and 1080p is requested explicitly). Veo's audio can't be turned
off on the Gemini API, so both prices include audio we throw away.
**Recommend:** after `make smoke`, run the one-clip Veo check twice, once per model
(`VEO_MODEL=... pytest -m live_veo tests/test_live_optin.py`; about €3.50 and both of the day's 2
clips), and compare the clips. If Lite looks good enough for calm B-roll, add
`VEO_MODEL=veo-3.1-lite-generate-preview` to `.env`. If your `.env` already sets `VEO_MODEL`,
that setting wins over the default.

## 2026-09-29 — Eleven v4 for the narration? (taste: listen first)
**What:** whether narration moves from `eleven_multilingual_v2` to ElevenLabs' Eleven v4
(reportedly launched 2026-09-28).
**Why:** v4 is ElevenLabs' newest model, reportedly built for long-form consistency and a
little cheaper at list price ($0.08 vs $0.10 per 1,000 characters; $0.022 until 12 October;
secondary sources, D21). But reportedly it has no speed setting, and our calm pace is `speed`
0.85. v4 may read faster, which makes films shorter than planned and less sleepy. Only
listening can tell (D21).
**Tried:** made it a one-line switch that sends v4 only the settings it reportedly takes, keeps
every paid narration cached for the current model, and prices v4 separately. Nothing live (no
keys here).
**Recommend:** once the keys are in, run `pytest -s -m live_voice tests/test_live_optin.py`
(about €0.12). It writes four versions of one calm line (current; v4; v4 with a `[slowly]` tag;
v4 sent `speed` too, which shows whether v4 really ignores or refuses it) and prints their words
per minute. `make smoke` never runs it. If v4 sounds calmer or better and its pace is close to
120 words/min, add `TTS_MODEL=eleven_v4` to `.env` and tell me, so I can set WORDS_PER_MIN to
the measured pace. If only the `[slowly]` version works, I'll add the tag to every scene.

## 2026-09-30 — The new repository: public or private, and `main` or `auto/dev`?
**What:** two settings for `Beastro12/edu_video`.
**Why:** the note that recorded the move (PROGRESS, 2026-09-30) calls the repository private,
but GitHub lists it as public. The same note names `main` as the working branch, while CLAUDE.md
says `auto/dev` and this environment's rule is to branch rather than commit to the default
branch.
**Tried:** nothing changed on GitHub. No key or `.env` has ever been committed (checked on
2026-09-27), so being public exposes the code and docs, nothing secret. Work continues on
`auto/dev`, pushed there; `main` has only what the move put there.
**Recommend:** make it private if you didn't mean to publish the project (Settings → General →
Danger Zone → Change visibility). Merge `auto/dev` into `main` when you like what's there, or
tell me to push to `main` directly.

## 2026-09-30 — Faster film encode: bigger files, or softer Veo scenes? (P1-9, D22)
**What:** whether the film's final encode trades file size or Veo quality for speed.
**Why:** today it's x264 medium crf 18, the slowest step left: 0.7–1.2 s of encoding per second
of still scene (measured across runs). Only x264 veryfast halves it, and then something gives:

| option (`FILM_X264`) | film encode, stills | quality (SSIM vs today) | file size (hard test image) |
|---|---|---|---|
| today: medium crf 18 | — | — | — |
| veryfast crf 15.5 | −50% | stills and Manim the same (within 0.0005); Veo scenes −0.007 | +1% to +16% |
| veryfast crf 13 | −47% to −51% | the same everywhere (Veo −0.0003) | +32% to +68% on stills, +26% on Veo |

- **Time:** for a 15-min film that saves roughly 3.5–6 minutes per render. That's an estimate:
  about 10 minutes of still scenes × 0.7–1.2 s per second × half.
- **Veo:** Veo makes at most 2 new clips a day (`VEO_MAX_PER_DAY`), so a film has few Veo
  scenes. A −0.007 SSIM on grainy footage means the grain
  is rendered a little differently; whether you'd see it is not verified.
- **Size:** real stills are darker and simpler than the test image, so the size growth is
  probably smaller in real films; not measured either.

**Tried:** 14 settings, including x264's `tune grain` (quality kept, files 1.5–3× bigger) and
`tune film` (no help); none met the bar (D22). Veo clips now have their own encoder setting, so
changing `FILM_X264` doesn't also degrade them. Nothing else changed.
**Recommend:** keep today's setting until the first real film exists. Then, if render time
matters, set `FILM_X264 = ("veryfast", 15.5)` in `config.py` for that film, watch a Veo scene,
and compare file sizes. That one line is the whole change.

## 2026-10-14 — FYI: after pulling, reinstall from the lock once (P1-11)
**What:** run `pip install -r requirements.lock` in your venv (Python 3.11) once.
**Why:** `make check` now also checks that installed versions equal the lock. A venv installed
from `requirements.txt` today resolves 19 packages to newer versions (anthropic 1.13.0, manim
0.22.0, …), so its `make check` fails until it is reinstalled. The failure message says the
same. `scripts/run_autonomous.sh` uses the same venv.
**Tried:** a fresh venv from the lock passes `make check` here (Linux, Python 3.11.15). Not
tried on macOS. From PyPI listings: on Apple silicon with Python 3.11, everything has a wheel
except pycairo (built with the brew cairo you already have) and srt (pure Python). On an Intel
Mac, cryptography 50.0.1 would build from source.
**Recommend:** `python3.11 -m venv .venv` if your `python` is newer.

## 2026-10-14 — The first film's look: is this what you meant? (taste)
**What:** you asked for "kurzgesagt style + others I said I like". I read that as:
- Kurzgesagt-inspired pictures: flat vector shapes, rich colour on deep navy, soft stars (`--style
  flat`);
- with SleepOnPhysics' calm voice, pacing and music, the only other style on record (CLAUDE.md).
The narration stays calm because CLAUDE.md's hard rule says so (D25).
**Why:** if you also want Kurzgesagt's lively, joke-dense narration, that changes a hard rule in
CLAUDE.md and the script prompts, so it's your call. If "others I said I like" means channels I
don't know about, name them.
**Tried:**
- The flat look has not been seen yet, because there is no Google key here.
- P3-5 (2026-10-25) took photographic and medium words out of the 11 descriptions that had
  them. The wording is now neutral, so the same script serves calm or flat.
- Three stills to watch, from the review:
  - scene 22's web with water droplets may still read as a macro photo;
  - scene 31's magnifier lies flat on the table, where it would enlarge little;
  - scene 29's two discs may come out far apart.
  Each has a one-line rewrite ready if it drifts.
**Recommend:** on the first live run, look at the first few stills in `build/<slug>/visuals/`
before letting the rest run (Ctrl-C is safe; the run resumes). Tell me if the medium drifts:
- the fix is a stronger flat suffix or a flat-only line for the still critic;
- calm films are unaffected either way.

## 2026-10-14 — FYI: a second of stillness at the end of every film (P2-7, pacing)
**What:** the closing fade to black used to start about a second before the last word ended. Now
the last scene holds about a second after the last word, then fades over the same 2.5 s.
Films are 2.1 s longer.
**Why:** a fade that dims the last words felt rushed for a sleep film. A shorter fade (1.4 s) was
the other option, and is abrupt.
**Recommend:** keep it. Otherwise change `FINAL_TAIL_S` in config.py (at least `FADE_OUT_S`).

## 2026-10-14 — Look at the first real thumbnail (P2-2, taste)
**What:** `build/<topic>/thumbnail.jpg`, made with the film.
- The picture is from the image model, with no still critic (D29).
- The title is drawn by us: "A Small Lit Stage" large, "Global Workspace Theory and Language
  Models" smaller.
**Why:** the prompt says "No text", but nothing checks the picture for stray letters, and it's
the picture viewers see most. The layout has only been seen on stand-in backgrounds.
**Recommend:** if the picture has letters in it or the composition fights the title, say so. I'd
then add the still critic for this one picture, or adjust the composition note. To redraw just
the thumbnail, delete `thumbnail.jpg` and the picture it used.

## 2026-10-15 — The first film's budget: €10 covers the typical case, not the worst (money)
**What:** `--estimate` for the first film (dummy Google key, so the stills are priced; nothing
called):
- **without Veo:** €3.31 typical, €10.96 worst case;
- **with Veo:** €9.06 typical, €16.24 worst case.
The worst case is every critic round and every Manim retry, plus every still rejected twice.
**Why it matters:** `BUDGET_EUR` is €10 for all runs together, including `make smoke`. The cap
stops the run before it overspends (`BudgetExceeded`), so nothing is lost: raise the budget and
rerun the same command, and it resumes without paying twice. But a worst-case run would stop
before the film is finished.
**Recommend:** `BUDGET_EUR=15` in `.env` for the first film without Veo. With Veo, `BUDGET_EUR=20`,
or decide after seeing the no-Veo film. The run report shows what it actually cost.

## 2026-10-16 — The opusplan settings and agent definitions (settings: yours to approve)
**What:** two changes, proposed in chat before 2026-10-14 and still waiting for your explicit yes:
- in `.claude/settings.json`, `"model": "opusplan"` and `"effortLevel": "high"`;
- an offline-tests-only hook for the Haiku tests agent.
The agent definitions themselves (`.claude/agents/implementer.md`, `tests.md`, `search.md`,
`docs.md`, and the updated `reviewer.md`) are written as of 2026-10-16, because you asked for the
Opus→Sonnet→Haiku workflow to be created (docs/WORKFLOW.md).
**Why:** settings change how every future session runs and what it may do without asking, so you
approve them rather than Claude.
**Recommend:** yes to `opusplan` + `high` for sessions started in edu_video. Note that unattended
runs then implement on Sonnet, which the ledger shows is as reliable as Opus here when specs state
their invariants (docs/AGENT_LEDGER.md A4).

## 2026-12-16 — Start here (next stop): what changed, and three small things for you
**Done since 2026-12-15** (all on `auto/dev`, each spec-checked, reviewed and run through the full suite; details in
docs/PROGRESS.md):
- **P3-9, the build remembers whether Veo is allowed (D35).** Run once with `--no-ai-video` and later runs
  without the flag stay off; `--ai-video` turns it back on. If the record can't be saved, the run stops and says
  which flag to retype. **Mind:** deleting `build/<slug>/ai_video` puts the build back on the default, which is Veo
  on; the refusal messages now say so.
- **P3-8, the run report for the first live runs (D36).** It shows how hard the levelling worked, how many
  attempts each still took, how close each QA check came to its limit, and the estimate made at the start next to
  what the run spent.
- **P1-17, P1-21, P1-22, test hygiene.** Two test-order leaks are fixed. A check now fails `make check` on a
  repeated BACKLOG or DECISIONS id.
- **P1-20, a record in an odd shape** (a folder, a pipe, a broken link, non-UTF-8 text) is one line, never a
  traceback or a hang. A link that one build's record made into another's is replaced, so one build can't flip
  another's Veo choice.
- **P1-23, the brief's stamp (`brief.key`) and the kept `brief.md` stay in step**, and a stamped build never
  silently drops its brief. **One deliberate change to D23 (scenario 8):** a build whose script you deleted
  now goes on with its kept brief. To start over *without* a brief, also delete `brief.key` and `brief.md`
  (the refusal message lists them).

**For you:**
1. **Delete the merged work branches** (only you delete branches): `wip/hygiene`, `wip/p1-14`, `wip/p1-20`, `wip/p1-23`, `wip/p1-24`, `wip/p1-16`, `wip/p1-15`, `wip/p1-25`,
   `wip/p2-8`, `wip/p3-10`, `wip/p3-7`, `wip/p3-8`, `wip/p3-9`. Everything on them is on `auto/dev`.
2. **One edit to CLAUDE.md, yours to keep or revert.** At P3-9's acceptance (481c062) I added `--ai-video` to the
   command line under "Commands": `[--no-ai-video | --ai-video]`. No hard rule forbids it, but an earlier note
   here says I don't edit CLAUDE.md myself.
3. **Still open from before:** the opusplan settings (2026-10-16), music rights, and the first film's budget.
   The live steps in PLAN (the first preflight with RECORD_LIVE=1, `--tts-sample`, `make smoke`) wait for your keys.
