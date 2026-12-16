# Spec — P3-8 fix round 1

**Why.** Review acdb0 (Opus, 2026-12-16): ACCEPT, no Critical. Two Warnings are one test each, plus S1
(a contradictory line) and one cheap S2 test. Branch wip/p3-8 at a4f0726. No behaviour changes except
the S1 wording.

## State table (binding)

| # | Input | Report shows | Today | Test |
|---|---|---|---|---|
| W1 | ledger €0.998 vs typical estimate €1.000 (−0.2%) | `(−0% …)` is never shown: `(+0% of the estimate)` or the % rounded with its sign kept only when non-zero | right (a4f0726) but unpinned | new; must fail with `_signed`'s `"−" if x < 0` (reviewer R6) |
| W1b | ledger €1.002 vs €1.000 | `(+0% of the estimate)` | right | same test, parametrized |
| W2 | a hand-written review log, 3 attempts, `accepted` = attempt 2's still | `still: accepted on attempt 2 of 3` | right, unpinned | new; must fail with `at = len(attempts)` (R16) |
| S1 | a narration with measured_lufs at or below `assembly.SILENT_LUFS` (the guard is `loudness > SILENT_LUFS`, assembly.py) (left alone by `_level_decision`) | not in "Off target"; listed as `Silent (left as is): scene <id>` on its own line; omitted when none | listed as off target, contradicting the next sentence | new; plus the row-2 test unchanged |
| S2 | QA value NaN | margin None; qa.json valid strict JSON (null) | right, unpinned | new; must fail with R4 (`_strict` handles only inf) |

## Rules
- Mutations R6, R16 and R4, plus "silent counted as off target", each in a scratch copy and each killed.
- Targeted tests while working; one full `make check` under the shared lock at the end.
- Push wip/p3-8 after the commit.
- Report: the commit, the suite count, the mutation table, and any deviation.

## Design check acdb0 (Opus, 2026-12-16): GO-with-changes, binding E1–E4
- **Row S2 corrected.** A NaN value gives *no `margin` key* (`check` leaves it out when it is None),
  and the Margin column shows `—`. W1b is a regression check only; it kills no mutation.
- **E1. W1 test.**
  - Drive it through `Run._estimate_lines` with a canned `Estimate` and ledger rows (€0.998 vs
    €1.000), not `_signed` directly.
  - Add a −0.6% case → `(−1% …)`, so a fix that drops every minus sign is also caught.
- **E2. W2 test.**
  - The hand-written log must pass `_read_review`: `attempts` is a list of dicts, each with a `still`;
    `accepted` is a string.
  - Pin `STILL_REVIEW_RETRIES = 2`.
  - Write the log after the run's still stage, or use a canned `SceneRow`.
- **E3. S1 rule.**
  - A scene is silent only when `_number(measured_lufs)` is not None and is ≤ `assembly.SILENT_LUFS`.
  - A missing or non-finite value keeps today's handling.
  - Silent scenes are left out of "Off target". The new line reads `Silent (left as is): scenes <ids>.`
  - Tests:
    - more than one silent scene;
    - a kept (cached) silent decision;
    - exactly −69.0, which is silent;
    - −68.9, which is not;
    - a silent scene counted as not limited ("limited 0 of n");
    - no boost line when nothing is limited.
  - Mutations: "`<` instead of `≤`" and "silent counted as off target".
- **E4. S2 test.**
  - Fake `qa.loudness` to give a NaN integrated value.
  - Parse qa.json strictly: `json.loads(text, parse_constant=fail)`, where `fail` raises.
  - Assert `passed` is False, the value is null and there is no `margin` key.
  - It may be parametrized next to the −inf test.
