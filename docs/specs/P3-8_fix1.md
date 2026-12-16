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
