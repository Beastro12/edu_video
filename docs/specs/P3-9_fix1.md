# Spec — P3-9 fix round 1

**Why.** Review a0827 (Opus, 2026-12-16): ACCEPT, no Critical or Warning; suggestions S1–S4.
Adversary a34bb (Haiku): 1 of 3 sequences fails (adv_1). Branch wip/p3-9 at 046e02a.

## The finding (adv_1), diagnosed
`film.run("--no-ai-video")`, where the write of `build/<slug>/ai_video` raises (full disk). The run stops
before any render and buys nothing. A later `film.run()` with no flag finds no record and is on by default:
2 Veo requests, printed as "ai video: on (default)", with no warning.

**Cause.** When the write fails, the person's choice exists nowhere, and the failure only shows up as a
bare `OSError` traceback. Nothing tells the person that the `off` they typed was not kept.
- Not fixable by persistence: if the one write fails, there is nothing to remember.
- Not fixable by refusing a no-flag run on a build with no record: that breaks spec P3-9's rule that the
  default (on) reaches builds made before the record existed.

**So the defect is the silent loss, and the fix is twofold:**
- (a) the failed run says, in words, that the choice was not saved and what to type next;
- (b) the money record is written first, so a failure of the style write can no longer cost the Veo choice.

## State table (binding)

| # | Record before | Flag | What fails | Run outcome | Record after | Veo requests |
|---|---|---|---|---|---|---|
| 1 | none | `--no-ai-video` | the ai_video write | Stops before the script stage, exit ≠ 0, with message M (below) on stderr. `run_report.md` reason contains M. | none | 0 |
| 2 | `on` | `--no-ai-video` | the ai_video write | As 1. M also says "the build still says on". | `on`, bytes unchanged (atomic write) | 0 |
| 3 | `off` | `--ai-video` | the ai_video write | As 1, with choice `on` and the flag `--ai-video` in M. | `off`, unchanged | 0 |
| 4 | none | `--no-ai-video` | the style write (after the ai_video write succeeded) | Stops as today's style failure. | `off` | 0 |
| 5 | any | anything that needs no write (unchanged, or default-on) | the ai_video write would fail | No write is attempted, so nothing fails; run as today. | unchanged | as today |
| 6 | none (after row 1) | none | — | On by default, as spec P3-9. Accepted; a D35 known limit. | none | as today |

**Message M** (one line; wording free, content binding): the path of `ai_video`; the error class (e.g.
`OSError`) and its text, never a key; "your Veo choice (<choice>) was NOT saved"; and "rerun with
<the flag>". In rows 2–3 it also says what the build still says.

**Exception type.** Keep it an exception (not `ap.error`/exit 2): the run is inside `recording`, which
must write the report. A new `RecordNotSaved(OSError)`, or re-raising with M, is fine.
- Requirement: the existing top-level handling prints M once, with no traceback, and exits non-zero.
- If `pipeline.main` today lets an `OSError` escape as a traceback, add the narrowest handler, for this
  error only.

## Ordering (binding)
At `pipeline.py:911-913`, inside the same `_brief_conflict(...) is None` guard, call `_record_veo` before
`_record_style`. Update both comments. A refused run still writes neither (spec scenario 7, unchanged).

## Reviewer suggestions in this round
- **S2.** `run_report.py` `_veo`: append "(rerun with --ai-video to allow it)" only when
  `ai_video.available()`. Without a key, the header has no hint; the Next steps line already names both.
  Add 1 test for each side.
- **Not in this round:** S1 (dangling symlink, shared with `style`) and S4 (style record traceback).
  The orchestrator files them as one BACKLOG item. S3 (the CLAUDE.md flag list) is done by the
  orchestrator at acceptance.

## Tests
- Replace the adversary's `test_adv_1_…` with rows 1–4 of the table, each parametrized or separate. Put
  them in `tests/test_adversary_p3_9.py`; take the file from `/home/user/wt/adv-p3-9/tests/`, and keep
  adv_2 and adv_3 unchanged.
  - Each row asserts: the outcome, M's binding parts (substrings), the record's bytes after, and
    `film.veos == []`.
- Row 6 is pinned as documented behaviour: after row 1, a no-flag run is on by default. One assert, with
  a comment that points at D35's known limit.
- Mutations, each in a scratch copy and each killed:
  - the old order (style first) — killed by row 4;
  - M without "rerun with";
  - M naming the wrong flag;
  - the S2 hint without the key check.

## Done when
- `make check` is green under the shared lock.
- Push wip/p3-9 after each commit.
- Report: the commits, the suite count, the mutation table, and any deviation, with its reason.

## Design check a638b (Opus, 2026-12-16): go, binding amendments E1–E9
- **E1.** `class RecordNotSaved(OSError)` in pipeline.py, always built with one argument M (`str(e) == M`). In
  `_record_veo`, wrap only the `_write_text` call: `except OSError as e: raise RecordNotSaved(M) from e`. The
  `_recorded_veo` read and KeyboardInterrupt are untouched.
- **E2.** M puts the binding parts first: "your Veo choice (<choice>) was NOT saved; rerun with <flag>"; then
  "the build still says <on|off>" (rows 2–3); then the path, `type(e).__name__` and `e`. (`_stop` cuts at 300
  characters, and an OSError text can carry a long `.partial-…` path.) Row 1's report assert checks
  "rerun with" inside the `Outcome:` line.
- **E3.** In `main`, wrap the `with run_report.recording(...)` block in
  `try/except RecordNotSaved as e: print(e, file=sys.stderr); sys.exit(1)`.
  - Not `sys.exit(str)`.
  - Catch nothing broader: any other OSError keeps its traceback.
  - Tests: `SystemExit.code == 1`; M exactly once in captured stderr; no "Traceback".
- **E4.** Row 1 corrected: the run **stops in the script stage, before `get_script`**. The tests assert that
  `script.json` is absent and that the report's Outcome starts with `stopped at script: RecordNotSaved`.
- **E5.** New row 1b: no record, `--ai-video`, the ai_video write fails. Outcome as row 1, with choice `on`
  and flag `--ai-video`; record after: none; 0 Veo requests.
- **E6.** Rows 1–2 get a variant that fails inside `atomic_output`: patch `os.replace` to raise only for a
  target named `config.VEO_FILE`. Assert the record's bytes are unchanged and no `*.partial*` file is left.
  Add a mutation that writes without `atomic_output`, killed by this variant.
- **E7.** Row 5 runs the failing-write fake for (no record, no flag), (off, `--no-ai-video`) and
  (on, `--ai-video`). Each run finishes, the record is unchanged, and Veo requests are as today.
- **E8.** S2: change tests/test_veo_record.py:526-527 to expect no hint without a key. Line 512 stays as the
  key-present test. Add a mutation that removes the `available()` check.
- **E9.** Comments:
  - pipeline.py:912 → "first, before the style: a failed style write can't cost the Veo choice";
  - pipeline.py:913 → "before get_script, like brief.key".
