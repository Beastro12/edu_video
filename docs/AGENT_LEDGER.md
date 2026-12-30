# Agent ledger and streak analyses

Pietro, 2026-10-16: when a subagent returns work that needs fixing twice in a row, or succeeds
three times in a row, find out why. Was it the task, the instructions, or its method? Should it be
replaced? And what does it think is worth exploring?

This file is the record. docs/WORKFLOW.md says how rounds are run and logged from now on.

## Definitions
- **Round:** one hand-back from an agent: its first run, or a SendMessage that resumes it.
- **Implementer round:**
  - *success* = the next review found no Critical. Warnings are allowed. Accepted rounds that no
    reviewer saw are marked (unreviewed).
  - *needs fix* = the review found a Critical, or the round left a gap that took another
    implementer round.
- **Reviewer round:** *success* = its Critical calls held up when they were fixed, and it raised
  no false Critical.
- **Critical** (adopted 2026-10-16, from reviewer a84d's proposal):
  - an acceptance criterion isn't met as written; or
  - a reachable path silently produces wrong content, spends money unasked, or loses user work,
    however unlikely the path.
  - A refusal, or output that clearly shows what happened, is a Warning.
- **Triggers:** 2 needs-fix rounds in a row, or 3 successes in a row, for one agent instance; or
  the same pattern for one role and model across instances.

**Sources (verified):**
- the subagent transcripts (41 agents, 62 rounds);
- the main session transcript;
- a Haiku-built extraction:
  `/tmp/claude-0/-home-user-Mise/d564ebe5-c1cf-5ad9-a562-a240bb058770/scratchpad/ledger/` (session
  scratch: `agents.json`, `ledger.md`).
- Reviewer verdicts are parsed from the reports; flagged rows were checked by hand.

## Implementer rounds

**Era 1** (2026-09-27…30). The main session (Opus) implemented; an Opus reviewer subagent reviewed.
First review per task:

| Task | P0-1 | P0-2 | P0-4 | P0-5 | P0-6 | P0-7 | P1-1 | P1-2 | P1-3 | P1-4 | P1-5 | P1-6 | P1-7 | P1-12 | P1-8 | P1-13 | P1-9 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Critical | 0 | 1 | 0 | 1 | 0 | 0 | 1 | 0 | 0 | 0 | 1 | 1 | 0 | 0 | 0 | 1 | 1 |

- 7 of 17 tasks needed a fix on first review. Every fix passed re-review at the first attempt, so
  there was no instance of two needs-fix rounds in a row.
- Success streaks of 3 or more: P1-1's fix → P1-2 → P1-3 → P1-4, and P1-7 → P1-12 → P1-8.

**Era 2** (2026-10-14). Sonnet subagents implemented, the orchestrator (Opus) wrote the specs, and an
Opus reviewer subagent reviewed.

| Agent | Task | Rounds, in order |
|---|---|---|
| ae885 | P3-1, P3-3 | P3-1 r1 **needs fix** (Critical: changed brief reuses stale script) → r2 **needs fix** (self-flagged gap: stale brief.md) → r3 success → P3-3 r4 **needs fix** (Critical: all-or-nothing seeding) → r5 success |
| ad8d9 | P1-11 | r1 **needs fix** (Critical: KICKOFF.md still installed from ranges) |
| a758f | P3-2 | r1 success (W1: style not recorded) → r2 success (2 warnings, fixed by orchestrator) |
| a42cf | P2-3 | r1 success (no Critical, no Warning) → r2 success (unreviewed) |
| a664e | P2-7, P2-6 | P2-7 success → P2-6 success → fix round success (unreviewed) |
| a17ec | P2-2 | r1 taste change requested (not counted) → r2 **needs fix** (6 warnings incl. a hang and a paid re-buy; the Critical was the orchestrator's docs) → r3 success (unreviewed) |
| ad0eb (writer) | film script | r1 **needs fix** (critic: 21 issues; fact-check: 6) |
| ab1eb (critic) | film script | r1 success |

- First-round outcomes of Sonnet implementers, in time order: fix, fix, fix, success, success,
  success, success, fix. That is 4 of 8 needing a fix, against Era 1's 7 of 17. The samples are
  small: there is no evidence that Sonnet implements worse than the main Opus session did.

## Analyses

### A1. Needs fix twice in a row: ae885, P3-1 rounds 1–2 (and the same class in P3-3 round 4)

**What failed:** state across reruns. A changed brief reused a script written from another one; a
stale brief.md from an abandoned run was cited; an interrupted seed made the writer replace
reviewed chapters.

**Why:**
- **Instructions (the main cause; the orchestrator's).** The spec described one run. It never
  stated the invariant ("build/brief.md is the brief the script was written from"), nor what a
  rerun does when `--brief` changes or is omitted. Two of its lines combined into the bug ("without
  --brief, brief is None" and "overwrite if content differs"). Its "stop and explain rather than
  guess" made the agent flag a gap it could have closed (agent's account).
- **Method.** It tested each behaviour in one run, plus at most one rerun, and never ran crash,
  edit or change sequences ("the same blind spot twice", agent's account).
- **Task.** Cross-run cache and state invariants are the hardest class in this codebase. The
  reviewer's checklist line "can a changed input reuse a stale cached file?" led straight to
  both Criticals.
- **Model fit.** The same agent's rounds 3 and 5 succeeded once the invariants were spelled out.
  So the gap is inventing adversarial sequences unprompted, not the mechanics (agent's account,
  consistent with the record).

**Replace it?** No. Change the spec and the method instead (see Actions). The same class recurred
in P2-2 r2: buying a picture before checking freshness, and a stale thumbnail named after a
failed redraw. That shows a class problem, not an agent problem.

### A2. Three successes in a row: a664e, P2-7 → P2-6 → fixes

**Why:**
- **Task.** Small and local (mostly assembly.py), with outcomes measurable offline in dB, LUFS,
  samples and luma. P1-8 had left helpers and a baseline, so it reproduced the bug first.
- **Instructions.** The spec fixed the design and order, named the traps (loudnorm's silent
  fallback, limiter latency), stated a pin rule ("a clip-arg pin may change, a paid-file pin may
  not"), and said what to report.
- **Method.**
  - It measured before choosing an option; option A's silent fallback decided P2-6.
  - Its mutation checks found real gaps: a 48 kHz limiter, a bare-narration reading, a hard-coded
    rate.
  - It compared against HEAD (18 identical clip names) and built separate patches.

**But the streak hid two things:**
- **An orchestrator spec error.** "The last scene's visual target uses the final tail" re-keyed a
  paid Manim render against D9. The agent built it as written and reported it as a cost, not a
  conflict. The reviewer caught it.
- **A process violation.** A `git stash` in the shared tree took another agent's uncommitted
  work ("a lapse, not ignorance").

So a success streak isn't proof the spec was right.

**What to keep:** measure first; mutation checks; HEAD comparisons; patches built as it goes.

### A3. Success streak (4): reviewer a84d (P3-1 ×2, P3-3 ×2)

**Why:**
- **Method.** It turned every suspicion into a short sequence of real CLI runs on a scratch copy
  with Claude faked, recording what each run printed, called and wrote. It loaded HEAD's modules
  beside the new ones to settle byte-identity, and checked [A] lines sentence by sentence against
  the saved source.
- **Instructions.** The checklist's stale-cache line; concrete "extra points" per task; scope
  limits.
- **Its own correction.** One finding was a Warning, not a Critical. It asked for a written
  severity rule, now adopted above.
- **Across 28 reviewers in both eras,** every Critical in the record was accepted and fixed, and
  none was rejected as wrong (the orchestrator's record; nobody re-checked them independently).
  The Opus reviewer is the step that stopped every known Critical before commit.

### A4. Role-level pattern: Sonnet implementers went fix ×3, then success ×4, then fix

**The record.**
- The three needs-fix rounds: P3-1 and P3-3 (cross-run state) and P1-11 (scope).
  - P1-11's Critical came from the orchestrator's own instruction ("keep README edits minimal").
  - The agent had flagged KICKOFF.md as left alone.
- The four successes (P3-2, P2-3, P2-7, P2-6) followed specs that stated invariants explicitly:
  - "calm is byte-identical; pin it with old literals";
  - "the reading's key covers the narration; paid files keep their keys";
  - "a stopped run still writes the report".
- The next failure (P2-2) was again cross-run state (freshness before purchase), on a spec whose
  invariants section was thin.

**Cause.** Spec quality on state invariants, rather than the model.

**Efficiency (tokens, from the transcripts):**
- Implementers read 7M–36M input tokens each, mostly cache reads, against 0.6M–13M for reviewers.
  Cost grows with tool calls × context: a664e made 162 tool calls, and ae885 kept one context
  across 7 rounds.
- Full `make check` runs (7–10 min) were repeated 4+ times per task where a subset would have done.
- Rebuilding context at each re-review was the reviewer's biggest cost.

### A5. Needs fix three times in a row: the orchestrator (main, Opus), 2026-10-17
This is a self-analysis: the orchestrator can't be interviewed by anyone but itself. The evidence
is the live log and the specs in the scratchpad.

**The record:**
- **P3-7 spec.**
  - Design check a07d3 flagged that a film run without `--style` re-buys the pilot's pictures.
  - My binding fix refused a film build that records a *different* style. It missed a build with
    *no* record, which is the normal case for a new film.
  - Implementer acf40 found the gap and flagged it rather than deviating, because the spec forbade
    the fix.
- **Process.** I ran four full suites at once on 4 cores (load average 23). a1297's wall-clock
  test failed, and each suite took about 20 min instead of 12.
- **P3-5 spec.**
  - It said "each such cue is rewritten into flat-vector terms" and required "lens" in the cue
    list.
  - D25 says "a reviewed script serves any style", and "lens" was the subject of scene #31.
  - I had skipped the design check for this task ("content-only, no cache logic").
- **Earlier:**
  - P2-7's visual target (D9) and P1-14's flag invariant (D17);
  - constraints dropped in the plan merge.

**Why it happens:**
- **Every error is a rule from elsewhere that the spec didn't carry.** D9, D17 and D25 are
  standing decisions, and four cores is a fact about the machine. I write specs from the task's
  goal outward.
- **Both errors that reached code had gone round the design check,** the one step that reads a
  spec against everything else:
  - P3-5 skipped it;
  - P3-7's error was in my fix to a design-check finding, which nobody checked.
- **The P3-7 miss has a precise shape:** a recorded file with three states (none, same,
  different), and a fix that covered one of them. This is A1's cross-run-state cause, in the
  orchestrator.

**Why it fails:** the exception rule assumed only cache logic could conflict with a decision.
Content can too: D25 is about content.

**Why the work needs fixing:** the orchestrator writes specs, merges and runs agents in one
context. The check it saves time on is the one that fails.

**More efficient:**
1. No exceptions to the design check. P3-5's would have cost minutes of Opus. Skipping it cost
   an implementer round and a review round on W1 and W3.
2. A fix written in answer to a design-check finding is written as a state table: for each
   recorded file it touches, the rows none, same, different and malformed.
3. Each spec quotes the DECISIONS lines it relies on, not only their numbers, including what must
   stay shared (D25's "what every style shares").
4. Parallel work is planned against the machine: one full suite at a time. Done with `flock`, in
   WORKFLOW.md.

**Replace?**
- Not the model: these are steps skipped, not reasoning another model would do better.
- The design checker, an Opus instance with a separate context, already stands in for the
  orchestrator checking itself. The fix is to stop going round it.

**Idea worth trying:** a Haiku "spec linter" before the design check. It lists every DECISIONS
entry whose subject the spec touches (style, record, cache key, Veo, brief, seed) and pastes the
quoted lines into the spec. It is cheap, mechanical, and aimed at exactly this error class.

### A6. Success streaks: reviewer a43d9 (4 in a row), the design-checker role (3 in a row), and the adversary's first trial (2026-10-25)

**The record:**
- **a43d9:**
  - P3-6 review: found C1, a genai Client lifetime bug that had been in image_agent.py since P0-6, past every earlier review and about 520 tests;
  - P0-8 design check; P0-8 review; P3-6 re-review.
- **Design-checker role:** accdd, a07d3 and a43d9, all successes.
- **Adversary ad515 (Haiku, first trial):** from the spec and diff alone, 2 Criticals in P3-7 that 77 implementer tests and 21 mutations had missed.

**Why: the task, the instructions, or a method of its own?** All three. The decisive part was a method the agent chose. From the interview (facts the agent stated, with the files to show them):
- **Method.**
  - It removed one mock at a time and ran each mutation under its own socket tripwire (`probes/p3-6/nettrip.py`), which reviewer.md does not ask for.
  - One run printed "0 sockets reached" where a real SDK with no mock should have reached one. It stopped to explain that result instead of moving on, and the explanation was the bug.
- **Instructions.**
  - reviewer.md's "probe, don't only read… flag omitted" and the prompt's item (a), "can a test reach the network if a single mock is missing?", pointed it at the right place.
- **The task.**
  - The rule that every provider is faked forced it to build fakes at the transport level. That is the only level where the SDK's own object lifetime runs.
- **Why the others missed it** (the agent's inference, which fits the record): every real-SDK test injected `httpx_client=mock`, exactly the setup in which the SDK leaves its client open. Reviewers probed retries, money and keys, never object lifetime.
- **The design checkers in common:** all three prototyped against the code instead of only reading the spec.
  - accdd measured the master fix in advance;
  - a07d3 found that `ffmpeg -h` exits 0 for a missing filter;
  - a43d9 ran the regression test on the base before any code existed.
  This is A3's finding (a84d) again: probes beat reading.
- **The adversary in common:** it started from the spec's invariants and tried sequences across two runs or two processes. That is A1's class, which implementers keep missing.

**Wasted effort (the agent's own account):**
- A reviewer's flock'd full suite waited 23 minutes behind other suites and was then lost in a restart. A targeted run was always enough.
- Two checklist items overlapped.

**Ideas, adopted or queued:**
1. **reviewer.md** (adopted):
   - for each provider, one probe through the real SDK building its own HTTP client, faked below it, under a socket tripwire;
   - "explain every unexpected probe result before moving on";
   - reviewers run targeted tests; the orchestrator runs the full suite.
2. **The adversary leaves trial status:** it is standard for every task that persists state. Measured: 2 Criticals on its first run, at Haiku cost.
3. **P1-15 widened:** the autouse tripwire blocks `getaddrinfo` as well as `connect`. The P0-8 review found a DNS lookup that slips past a connect-only guard.
4. **P3-12 (new):** a fake-provider full run in `make check`.
   - One short film goes through the real SDKs and the real `requests` stack, with every provider faked at the transport, under the tripwire.
   - It catches lifetime bugs, SDK-upgrade breaks, and any path that unit tests fake away.
   - It comes after P3-10, whose recorded responses it can serve.

**Replace?** No. The instance ends with its task. What lasts is the method, now written into reviewer.md and the fixtures plan.

**A6 addendum (2026-10-26): ab947, 3 successes in a row** (the P3-9/P3-10 design check, the P0-9
design check, the P0-9 review).
- **The same causes as A6**, from its reports; there was no interview, because resuming a
  ~400k-token context costs more than it would add (the orchestrator's choice):
  - it prototyped before judging: it applied the P3-9 spec to two scratch trees and measured
    which pinned tests break;
  - it probed real SDK behaviour with the transport faked: redirects, `close()`, the retry
    predicate.
- **New in its method: proof from library source.**
  - It settled "is ConnectError ever raised after bytes were sent?" by reading httpcore's
    connect and proxy paths, with file:line references.
  - It did not leave the question as a risk.
  - That turned a judgment call into an orchestrator decision with evidence.
- **Its probe table of wrong fixes changed the spec before any code** (`HttpOptions()` without
  retry options, an unchanged `retries.call`). Both looked right and would have billed twice.
- **Adopted:** reviewer.md's design mode gains "for each fix the spec proposes, probe the
  plausible wrong variants too, and table what each one does".

### A7. Role-level needs-fix streak: Sonnet implementers, 2026-10-25/26 (P3-6 r1, P3-7 r1, then P1-14 r1, P3-7 r3)

**The record:**
- **The four Criticals:**
  - P3-6: an inline genai Client closes its own HTTP client;
  - P3-7 r1: an unfinished review log copied mid-pilot, and a check-then-replace fallback;
  - P1-14: a Ctrl-C inside `Thread.start()` orphans a worker;
  - P3-7 r3: a pilot still running slips an unfinished log past a check that runs before the walk.
- **Successes in the same span:** P3-5, P0-8, P3-4 and P3-7 r2.

**Why: one class of bug.** Every Critical sits where the implementer's own tests cannot reach:
- **(a) inside a library's internals:** the SDK's object lifetime, CPython's thread start;
- **(b) between two processes or threads at once:** a pilot running while `copy` runs; a press
  landing mid-call.

The implementers' tests were thorough within their reach: 70–90 tests each, 9–21 mutations
killed. That reach is fakes at the factory, sequences run one at a time, and a signal raised at a
point of the test's own choosing. Every Critical was found by an agent that stepped outside it:
- the real SDK with the transport faked (a43d9);
- 500 real signals at random times (a08ee);
- SIGKILLs and slowed writes against a concurrent run (a4b92);
- invariant-first sequences across two runs (adversary ad515).

**Is it the instructions?**
- In part. implementer.md asks for state across runs (A1), but not for the two things that found
  these: real internals and real concurrency.
- The test fixtures make the narrow path the easy one. conftest fakes `make()` and blocks
  `requests` wholesale.

**More efficient:**
1. **implementer.md:** for any change that touches a provider call, a signal or interrupt path, or
   a file that two processes share, the report must include:
   - one real-SDK test with the transport faked (D30);
   - a real-signal test at each blocking point the change introduces or wraps;
   - one two-process test (a second process acting on the same build).
   An implementer who can't write one names the reason under ASSUMED.
2. **A probe kit (P1-19):** the reviewers' harnesses, kept as reusable files.
   - They are the socket tripwire, the real-signal driver, the slowed-write SIGKILL harness, and
     the transport fakes per provider.
   - The idea is a84d's, not yet adopted until now. Each reviewer rebuilt these from scratch,
     which was the biggest reviewer cost.
3. **Specs** (orchestrator): for each blocking call or shared file a task touches, the state table
   gets a "while another process or thread…" row.

**Replace?** No.
- The model wasn't the limit. These paths need a different harness, not a different reasoner.
  The same Sonnet instances closed every finding in one round once shown the probe.
- Opus reviewers with probes stay the step that finds this class. The adversary (Haiku) found two
  of the six, at a fraction of the cost.

### A8. The loss: a container replacement deleted every unpushed piece of work (2026-11-06)

**What was lost:**
- P2-8/P2-9: accepted, merged locally, never pushed.
- P3-7: four rounds.
- P1-14/P3-4: round 1, and round 2 in progress.
- P3-10: in progress.
- Every spec, probe, review harness and worktree in the scratchpad.
- Roughly 25 agent rounds of work.

**Safe:** auto/dev to a1d7b6b on GitHub, holding P3-5, P0-8, P3-6 and P0-9, and all docs to that
point.

**Why it happened.**
- The workflow pushed only at acceptance.
- Specs and worktrees lived in the session scratchpad and a local clone. Both are on the
  container's disk.
- Six earlier container restarts had kept the disk, which made it look durable. This one
  replaced it.
- The environment notes said so ("the container is reclaimed… anything worth keeping needs to
  be committed and pushed"), and the workflow didn't follow them. This is the orchestrator's
  failure.

**Fix:**
- Specs go in `docs/specs/` and are pushed.
- Every worktree branch is pushed as `wip/<task>` after every commit.
- The orchestrator pushes auto/dev after every merge, before the acceptance suite, and reverts if
  the suite fails.

**Recovery.**
- Five specs were rebuilt from the orchestrator's transcript.
- Redo specs for P2-8/P2-9, P3-7 and P1-14/P3-4 were written from the accepted designs and the
  reviews in that transcript, so the redo starts with every review finding already in it.

### A9. Success streaks (Opus reviewers and design checkers; Haiku adversaries) and the orchestrator's needs-fix streak (2026-12-16)

**The record (the live log below; no interview, which A6 found costly):**
- **Opus reviewers and design checkers, since A8:** afd95, acc45, a68c6, a514e ×3, a5ebc ×3, a0827, a638b: all successes. This trips both the per-instance trigger (a514e, a5ebc) and the per-role trigger.
- **Haiku adversaries:** a2650, a4d3f and a34bb, three successes in a row.
- **The orchestrator (main, Opus), three needs-fix in a row:**
  - 8078b89 committed without `make check` (lint red for 3 weeks);
  - the P3-9 spec, written 2026-10-26, never said what happens when the record's write fails (found now by a34bb);
  - 112ed97 reused the number P1-19 in BACKLOG (the probe kit had held it since e37ddf1). Renumbered to P1-20 at P3-9's acceptance.

**Why the reviewers' streak — the task, the instructions, or the method?** Mostly the definition. "Success" counts only Criticals that held up and false Criticals, never a miss. Checked against the record:
- **Reviewers did find real issues:** a514e's C-1, 7 of 19 mutations surviving; a5ebc's W1, a test that would print a key.
- **But in the last two tasks that persist state, the adversary found what the accepting review missed:**
  - P3-10: a4d3f's A1 (a same-second restart overwrites a recording) and A2 (a half file matches `*.json`);
  - P3-9: a34bb's adv_1 (a failed write of `off` lets a later no-flag run buy Veo, a Critical by the definition above).
- **The class is the same both times:** what happens when the persisting write itself fails or collides. Reviewers probe the decision logic (flags, records, races, keys) with mutations. Nobody told them to make the write raise.
- **So: the method is good, and the instructions have one blind spot.** The adversary covers it at Haiku cost, so the pair works. A reviewer's "success" overstates it.

**Why the adversaries' streak:** the task framing. adversary.md points them at multi-run, crash and hand-edit sequences from the spec's invariants, the class (A1) that implementers' fake-based tests skip.
- **One weakness:** a34bb's failing test asserted an invariant no implementation can meet (zero Veo after a lost record). It took the orchestrator and a design check to turn it into the right observable: a message that names the lost choice.

**Why the orchestrator's streak:** my own commits and specs have no gate. Two of the three were bookkeeping I did not check: the lint gate, and a BACKLOG number. The third was a spec state table with no row for "the write fails".
- **Related drift, also mine:** the P3-9 review prompt said "Full suite ONCE", against reviewer.md:39 (A6: "Use targeted tests. The orchestrator runs the full suite"). It cost 13 minutes of the shared lock.

**Actions:**
1. **The definitions (adopted here):** a reviewer round is *success (missed)* when an adversary or a later round finds a Critical-class issue in what it accepted. a0827 (P3-9) and a5ebc (P3-10 round 1) are re-marked below.
2. **WORKFLOW spec template (adopted):** every state table for a persisted file gets a "the write raises (full disk) / a name collides" row. That puts it in the spec, where both the implementer and the reviewer see it.
3. **adversary.md (adopted):** when a sequence fails, also say whether any implementation could pass it. If none could, name the observable that should change instead (a message, an exit code).
4. **My review prompts (adopted):** no full-suite line. reviewer.md:39 stands; I run the suite at acceptance.
5. **BACKLOG P1-22 (queued):** `make check` fails on a duplicate BACKLOG or DECISIONS id.

**Addendum (after P3-8, same day).** My spec streak went on: P3-8's spec needed 10 amendments and its fix
spec 4. All of them were caught at the design check, so none reached code. This is the design check
working as meant (A5): the cost is one Opus round per spec, against a fix round per error. There is no new
action. The pattern in my errors is facts about the code that I asserted without reading the line: the
name key, the retime, the unit, the provider names. So when I write a spec, I name the file:line for
each factual claim it makes about current code.

**Addendum 2 (after P1-20, same day).** Two triggers fired again.
- **Reviewer a272d: 3 successes in a row** (review, design check, re-review). This was not the
  rubber-stamping A9 feared:
  - in the code it was asked to accept, it found a money path that predates the diff (C1, reproduced:
    2 Veo clips);
  - it probed a TOCTOU window;
  - it confirmed the two equivalent mutants instead of taking them on trust.

  Nothing it accepted was broken later. What made the difference: it ran sequences across builds (a link
  into another build, then that build changes). That is the class A9 says reviewers missed, now prompted
  by the state-table rule.
- **My specs: needs fix again, at every design check**, now including a refusal message that would
  have sent a person to write into a FIFO.
  - The A9 file:line rule caught nothing this time. My errors moved from facts about the code to advice
    whose consequences I did not run.
  - New habit: any instruction a message gives a person is a sequence, and I put it in the state table
    as a row ("the person does what the message says; then what?"). The adversary's test (a) was
    exactly that row.

## Actions taken (2026-10-16)

| From | Change | Where |
|---|---|---|
| A1, A4, a84d, ae885 | Specs state invariants (each persisted file's writer and reader) and **acceptance scenarios as multi-run sequences** (rerun same, changed, omitted; crash mid-write; delete; hand-edit) that become tests | spec template, WORKFLOW.md |
| A2, a664e | **Design check** (Opus) before coding: the spec is read against DECISIONS; it lists cache keys, pins and paid files touched | WORKFLOW.md |
| A2, a664e | **One git worktree per implementer**; the orchestrator merges; no shared tree | WORKFLOW.md |
| A1, ae885 | Implementers close reversible, non-destructive gaps themselves and log them under ASSUMED; they ask only for deletions or policy | implementer.md |
| A1, ae885 | Trial: a **Haiku adversary** writes 3 rerun/crash/edit sequences from the spec and the diff, as tests | WORKFLOW.md (trial, measured) |
| A3, a84d | Written **severity rule**; a probe-sequence method for reviewers; a revision map ("which lines answer which finding") on re-reviews | reviewer.md, WORKFLOW.md |
| A2, efficiency | Each spec names a **fast test subset**; full `make check` once at the end; a Haiku agent verifies the implementer's `make check` claim | spec template, tests.md |
| efficiency | A fresh reviewer context per review, with the revision map, instead of one reviewer carrying 5 rounds | WORKFLOW.md |

**Ideas from the agents, not yet adopted:**
- a randomized operation-sequence test for cache state (ae885);
- Haiku checks [A] quotes against the source mechanically (a84d);
- probe harnesses kept as reusable files (a84d).
Each will be tried on the first task it fits, and logged here.

## Actions taken (2026-10-17)

| From | Change | Where |
|---|---|---|
| A5 | No exceptions to the design check, content-only specs included | WORKFLOW.md |
| A5 | A fix to a design-check finding is written as a state table (none / same / different / malformed) for each recorded file it touches | WORKFLOW.md |
| A5 | Specs quote the DECISIONS lines they rely on, including what must stay shared | WORKFLOW.md (spec template) |
| A5, process | One full test suite at a time (`flock`) | WORKFLOW.md, tests.md, implementer.md |
| A5 (trial) | Haiku spec linter before the design check: quotes the DECISIONS entries a spec touches | first used on P2-5's re-spec; measured here |
| A6 | Reviewers: one real-SDK probe per provider (own HTTP client, faked below it, under a tripwire); explain every unexpected probe result; targeted tests only | reviewer.md |
| A6 | Adversary leaves trial status: standard for every task that persists state | WORKFLOW.md, adversary.md |
| A6 | P1-15 widened to `getaddrinfo`; P3-12 fake-provider full run queued | BACKLOG.md |
| A7 | Implementers: a real-SDK test, real-signal tests at blocking points, and a two-process test, whenever the change touches those | implementer.md |
| A7 | Probe kit (the reviewers' harnesses kept as files) | BACKLOG P1-19 |
| A7 | State tables gain a "while another process or thread…" row per blocking call or shared file | WORKFLOW.md spec template |

## Live log (from 2026-10-16)
Rows are appended per round; see docs/WORKFLOW.md for the format.

Note on the orchestrator rows: the orchestrator's own work (specs, merges) is logged too. Its two
known spec errors were P2-7's visual target (D9) and P1-14's flag invariant (D17); the plan merge
dropped constraints. Those are the reasons the design check and the plan review exist.

| Date | Agent | Model | Role | Task | Round | Outcome | Notes |
|---|---|---|---|---|---|---|---|
| 2026-10-16 | a9a77 | Haiku | search (facts) | planning | 1 | success | 244-line cited fact sheet; found PLAN/NEEDS inconsistency (opusplan entry missing) |
| 2026-10-16 | aa621 | Haiku | search (ledger) | analysis | 1 | success | 41 agents / 62 rounds extracted; flagged rows hand-checked |
| 2026-10-16 | a7fc4 | Opus | planner A | planning | 1 | success | goal outcomes G1–G5; G4 (live-script film) and STOP-authorship gaps |
| 2026-10-16 | afd67 | Sonnet | planner B | planning | 1 | success | 13-risk table; pilot gate; narration bought before stills; guesses labelled |
| 2026-10-16 | main | Opus | orchestrator (merge) | planning | 1 | needs fix | plan review: 3 Criticals in the merge (pilot files need copying; no voice-sample tool; reruns can buy Veo); guesses stated as fact |
| 2026-10-16 | af9ed | Opus | plan reviewer | planning | 1 | success | every code claim checked; ACCEPT-with-edits, all applied |
| 2026-10-17 | accdd | Opus | design checker | P2-8/9, P1-14/P3-4, P2-5 | 1 | success | before any code: 1 DECISIONS conflict (D17 in P1-14), missing no-paid-key rule, ~15 traps; measured the master fix in advance |
| 2026-10-17 | a07d3 | Opus | design checker | P3-6/7/8 | 1 | success | before any code: 3 spec Criticals (ffmpeg -h exits 0 for a missing filter; a film rerun without --style re-buys stills; estimate line vacuous) |
| 2026-10-17 | — | — | (exception) | P3-5 | — | — | no design check: content-only task with no cache logic; logged as a deliberate exception |
| 2026-10-17 | main | Opus | orchestrator (spec) | P3-7 | 1 | needs fix | my design-check change refused a film build recording a DIFFERENT style but missed one with NO record (a film run without --style re-buys the pilot's pictures); found and flagged by implementer acf40, who kept to the spec |
| 2026-10-17 | main | Opus | orchestrator (process) | wave 1–2 | — | needs fix | 4 full suites at once on 4 cores (load 23): a wall-clock test failed for a1297 and each suite took 20 min; fix: one full suite at a time (flock), in WORKFLOW.md, tests.md, implementer.md |
| 2026-10-17 | a8b73 | Haiku | tests verifier | P3-5 | 1 | success | 520 passed, 7 deselected, matches the claim; a first run hit its own 20-min background limit at 83% (not a failure), rerun with a longer limit |
| 2026-10-17 | a3288 | Sonnet | implementer | P3-5 | 1 | success | no Critical; 3 Warnings (lens subject lost to the banned word "lens"; inflections missing though the comment promised them; rewrites added flat-only medium words against D25) |
| 2026-10-17 | a3c18 | Opus | reviewer | P3-5 | 1 | success | no Critical; probes: base files fail the new check (18 hits / 11 scenes), invariants byte-checked, full suite 520; W1 root cause traced to the spec's own required cue ("lens") |
| 2026-10-17 | main | Opus | orchestrator (spec) | P3-5 | 1 | needs fix | spec asked for "flat-vector terms" (against D25: "a reviewed script serves any style") and required "lens", the subject of #31; the design check was skipped as an exception. Trigger: 3rd needs-fix in a row → A5 |
| 2026-10-17 | a3a83 | Haiku | tests verifier | P3-6 | 1 | success | 598 passed, 0 failed at load 8–11, against the implementer's 597 + 1 failed at load 23: consistent with the load diagnosis; it called the claim "wrong" where the counts are consistent (an over-reading, not a false result) |
| 2026-10-17 | — | — | (environment) | wave 1–2 | — | — | 2nd session-limit stop (reset 12:30 UTC) with 7 agents running; resumed 2026-10-25 after a container restart, which killed every background suite. Cost: each agent re-checks its tree and reruns its suite. Trial: at most 4 agents at once, measured on the next waves |
| 2026-10-25 | a3288 | Sonnet | implementer | P3-5 | 2 (fix) | pending re-review | W1–W3, S1, S2, S4, S7, S8 as decided; STYLE_MEDIUM_CUES added; 1.1/1.2 edited beyond the list under "and similar", flagged by itself |
| 2026-10-25 | acf40 | Sonnet | implementer | P3-7 | 1 | pending review | make + copy, 70 tests, 15 mutations killed; flagged the no-record style gap instead of deviating from the spec |
| 2026-10-25 | acf40 | Sonnet | implementer | P3-7 | 2 (spec change) | pending review | copy records the style (a)–(e) tested; 6 mutations of the write killed |
| 2026-10-25 | main | Opus | tests verifier (direct) | P3-5 r2 | 1 | success | flock'd suite on 2081b04: 523 passed, matches; run by the orchestrator as a background command instead of a Haiku agent (no agent tokens) |
| 2026-10-25 | main | Opus | tests verifier (direct) | P3-7 r2 | 1 | success | flock'd suite on 7f1f8b7: 597 passed, matches |
| 2026-10-25 | — | — | (environment) | all | — | — | 3rd session-limit stop (reset 17:50 UTC), ~50 min after resuming 6 agents. The 4-agent cap now applies: 4 resumed (P3-5 re-review, P3-6 review, P1-14/P3-4, P2-8/9); P3-7 review and the P3-9/10 design check wait for a slot |
| 2026-10-25 | a437a | Sonnet | implementer | P1-14, P3-4 | 1 | pending review | flake root-caused (CPython signal race: SIGINT from a thread just before a lock acquire is seen only when the wait ends) and fixed by raising the signal synchronously; timing tests now assert peak in-flight calls; 9 + 15 mutations killed; reported the scratch-name collision |
| 2026-10-25 | a3c18 | Opus | reviewer | P3-5 | 2 | success | re-review: W1–W3 closed, no Critical or Warning; kept 1.1/1.2 edits with reasons; 6 optional suggestions (S1 taken at merge) |
| 2026-10-25 | a3288 | Sonnet | implementer | P3-5 | 2 (fix) | success | re-review found no Critical or Warning |
| 2026-10-25 | a1297 | Sonnet | implementer | P3-6 | 1 | needs fix | Critical C1: inline `google_client.make().models.get` can never send (the temporary genai Client's `__del__` closes its httpx client); 4 Warnings (key prefix printed when cut before redact; tier match; missing_permissions shape; guard test can go live) |
| 2026-10-25 | a43d9 | Opus | reviewer | P3-6 | 1 | success | C1 reproduced by the orchestrator independently (genai_lifetime.py); found the same bug PRE-EXISTING in image_agent.py:53 (every still → Manim on a real run), missed since P0-6; method: real SDK, transport faked, socket tripwire |
| 2026-10-25 | a43d9 | Opus | design checker | P0-8 | 1 | success | GO-with-changes; prototyped the fix and the test on base (fails with the right error, passes fixed, no socket); AST guard resolved by import with a self-test. Trigger: design-checker role 3 successes in a row (accdd, a07d3, a43d9) |
| 2026-10-25 | ad515 | Haiku | adversary (trial) | P3-7 | 1 | success | 3 sequences, 2 FAIL, both real and both Critical, reproduced by the orchestrator: an unfinished review log copied mid-pilot makes the film pay for a second review; on a disk without hard links the copy fallback can replace a film file. First trial run: it caught what 77 implementer tests and 21 mutations missed |
| 2026-10-25 | acf40 | Sonnet | implementer | P3-7 | 1 (found after r2) | needs fix | the two adversary Criticals (above) are in round 1's copy code; both on paths that combine two runs or two processes, again A1's cross-run-state class |
| 2026-10-25 | acf40 | Sonnet | implementer | P3-7 | 2 (spec change) | success | the style record (a)–(e); the adversary's sequences found nothing in it |
| 2026-10-25 | main | Opus | tests verifier (direct) | P1-14, P3-4 | 1 | success | flock'd suites: 2ab8998 alone 523 passed; 84a1642 553 passed; both match the claims |
| 2026-10-25 | — | — | (environment) | all | — | — | 4th session-limit stop (reset 22:50 UTC) with the 4-agent cap in force; container restarted again. The cap did not prevent the stop: the window's budget, not concurrency, bounds throughput. What concurrency changes is how much in-flight work a stop interrupts. Lever that matters: tokens per accepted task (fewer rounds, verification without agents, resuming the same reviewer) |
| 2026-10-25 | a1297 | Sonnet | implementer | P0-8 | 1 | pending review | real-SDK tests fail on base with the SDK's own error; import-resolving AST guard with a 15-case self-test; a "fix" of `models = make().models` killed |
| 2026-10-25 | a1297 | Sonnet | implementer | P3-6 | 2 (fix) | pending re-review | C1 + W1–W4 + 2 suggestions; 14 mutations; reported the same cut-before-redact leak still in pipeline.py and retries.py |
| 2026-10-25 | acf40 | Sonnet | implementer | P3-7 | 3 (fix) | pending review | both adversary Criticals fixed as decided; found and closed the same check-then-replace hole in its own style-record write, unasked; adversary tests adopted |
| 2026-10-25 | adb7c | Sonnet | implementer | P2-8, P2-9 | 1 | pending review | constant-gain master with a keyed reading file; sample-exact cut added to keep D12 (3 existing tests caught the 60–110 ms short audio); 2.0 dB AAC margin measured over 16 films and labelled empirical; reported a pre-existing test-order leak (test_qa sets assembly.W/H) |
| 2026-10-25 | a43d9 | Opus | reviewer | P0-8 | 1 | success | no Critical; W1: two breaking forms (relative import, factory alias) slip the AST guard, not in code (follow-up); DNS-before-connect gap in the test socket guards (to P1-15) |
| 2026-10-25 | a43d9 | Opus | reviewer | P3-6 | 2 | success | C1, W1–W4 closed, re-probed (secrets, money, shapes, ffmpeg); merge-order Warning: P3-6's --image needs P0-8; confirmed the 4 remaining cut-before-redact sites, and 3 look-alikes safe. Trigger: 4 successes in a row → interview, A6 |
| 2026-10-25 | a1297 | Sonnet | implementer | P0-8 | 1 | success | no Critical (W1 is a guard-coverage follow-up) |
| 2026-10-25 | a1297 | Sonnet | implementer | P3-6 | 2 (fix) | success | re-review: all closed, no Critical |
| 2026-10-26 | main | Opus | tests verifier (direct) | P0-8+P3-6 on auto/dev; P3-7 r3; P2-8; P2-9 | 1 | success | 647 / 621 / 580 / 593 passed; each matches its implementer's claim |
| 2026-10-26 | a08ee | Opus | reviewer | P1-14, P3-4 | 1 | success | 2 Criticals in P1-14, both reproduced by the orchestrator: C1, a Ctrl-C inside `Thread.start()` during `submit` leaves an unregistered worker, so paid calls run after the flags clear (CPython 3.11 thread.py:199-200, threading.py:969); C2 (pre-existing), a Ctrl-C during the shutdown wait loses a started Veo job's ledger entry. 500-run real-signal statistics on head and base |
| 2026-10-26 | a437a | Sonnet | implementer | P1-14 | 1 | needs fix | C1 above; its tests raised before `super().submit`, so the path was never reached |
| 2026-10-26 | a437a | Sonnet | implementer | P3-4 | 1 | success | no Critical; W3: a stale record prints a rejection on every rerun |
| 2026-10-26 | ab947 | Opus | design checker | P3-9, P3-10 | 1 | success | GO-with-changes for both, with prototypes and SDK probes. 3 spec Criticals in P3-10 (httpx_client= loses redirects and hides D30; a hook that swallows a mid-read timeout; the voice ID in file names). Found a pre-existing Critical: genai retries the Veo start POST after a timeout despite D11. Design-checker role: 4 in a row |
| 2026-10-26 | a4b92 | Opus | reviewer | P3-7 | 1 (of r3) | success | C1 confirmed by the orchestrator (probe A1): the unfinished-review check runs before the walk, so a pilot still running can slip an unfinished log in; 3 Warnings (Veo pilot rerun command, dead-end refusal, messages), 7 Suggestions; 41+13 SIGKILLs and 30 style races with 0 violations |
| 2026-10-26 | acf40 | Sonnet | implementer | P3-7 | 3 (fix) | needs fix | C1 above: the check and the use were separated, a TOCTOU of the same cross-process class as round 1's |
| 2026-10-26 | a2650 | Haiku | adversary | P2-8, P2-9 | 1 | success | 3 sequences: changed narration and a crash between writes both pass (the rerun equals a clean build); a foreign reading is never applied; 1 finding: the spec's "an unchanged film runs no FFmpeg" contradicts the design check's "a deleted reading is read again"; the invariant is amended (with its reading kept) |
| 2026-10-26 | ab947 | Opus | design checker | P0-9 | 1 | success | GO-with-changes with a probe table: `HttpOptions()` without retry_options and an unchanged `retries.call` would each still start a second job; found post-send errors (RemoteProtocolError, ReadError, WriteError, unparseable 200) never recorded, on base too; proved ConnectError/ProxyError pre-send from httpcore's source |
| 2026-10-26 | main | Opus | orchestrator (spec) | P1-14 r2 | 1 | needs fix | my r2 design had the SIGINT handler set the ledger Events: a press while the main thread is inside that Event's set/clear deadlocks (probed); also no end-order rule, so a press could be swallowed. Caught by the design check before any code, as A5 intended |
| 2026-10-26 | a08ee | Opus | design checker | P1-14 r2 | 1 | success | GO-with-changes; deadlock and latency probed; install rule (asyncio.Runner's); end order; precedence; 8 table rows; the SIGALRM forwarder trap in its own probes |
| 2026-10-26 | — | — | (environment) | all | — | — | 5th session-limit stop (reset 11:20 UTC), container restarted; 4 agents resumed at 12:21 |
| 2026-10-26 | a1297 | Sonnet | implementer | P0-9 | 1 | pending review | 31 real-SDK tests (19 fail on base), real SIGINT through in_parallel; 13 mutations killed; went past the spec conservatively (BaseException with the record gated on 'may be on the wire'; stopping checked too), each flagged under ASSUMED |
| 2026-10-26 | ab947 | Opus | reviewer | P0-9 | 1 | success | no Critical; W1 (stopping during a 429 wait recorded as a lasting failure, against D19), W2 (pre-existing: a press between start and poll loses the record), S1–S3; merge with P1-14 r2 checked in a clone (one textual conflict, 87 passed) |
| 2026-10-26 | a1297 | Sonnet | implementer | P0-9 | 1 | success | review found no Critical |
| 2026-10-26 | ab947 | Opus | (analysis) | — | — | — | trigger: 3 successes in a row → A6 addendum (no interview: cost); reviewer.md design mode gains the "probe the wrong variants" rule |
| 2026-10-26 | a1297 | Sonnet | implementer | P0-9 | 2 (fix) | success (orchestrator-reviewed) | W1, W2, S1 closed; deviated from my W2 wording with a correct reason (my layout put the line after the start handler had been left); a dead line found by its own mutation R5 and removed |
| 2026-10-26 | main | Opus | orchestrator (spec) | P0-9 fix | 1 | needs fix | my W2 instruction was internally inconsistent; the implementer kept its intent and fixed the layout |
| 2026-10-26 | acf40 | Sonnet | implementer | P3-7 | 4 (fix) | pending re-review | C1 per-file check on the bytes read; W1–W3 and S1–S7; 17 mutations; reported one unreproduced A1 failure honestly instead of calling it a flake |
| 2026-10-26 | a9d94 | Opus | reviewer | P2-8, P2-9 | 1 | success | no Critical; 74 keys byte-identical to base; sync ±1 sample; limiter 0 delay (latency=0 control +239.8 samples); W1: the margin comment's -2.1 not reproduced (no-music path -1.7); W2: speech double-limited by up to ~4 dB (unverified on ElevenLabs); W3 comment; 7 suggestions |
| 2026-10-26 | adb7c | Sonnet | implementer | P2-8, P2-9 | 1 | success | review found no Critical |
| 2026-10-26 | main | Opus | tests verifier (direct) | P0-9 on auto/dev | 1 | success | 687 passed after the merge |
| 2026-11-19 | main | Opus | orchestrator (process) | all | — | needs fix | A8: unpushed work lost when the container was replaced; durability rules adopted; redo specs written |
| 2026-11-21 | a5401 | Sonnet | implementer | P2-8, P2-9 (redo) | 1 | success (orchestrator-checked) | the accepted design re-implemented from the redo spec; 735 passed on auto/dev |
| 2026-11-21 | acca4 | Sonnet | implementer | P3-7 (redo) | 1 | needs fix | review afd95: 3 Criticals; the 'finished' gate inferred from leftover files (an old manifest, the thumbnail stage) and a rerun command that writes a new script. Fix: the pipeline's own running marker plus the run-report outcome |
| 2026-11-21 | afd95 | Opus | reviewer | P3-7 (redo) | 1 | success (process slip) | C1–C3 probed at both worker counts. Its mutation script ran in the implementer's worktree once (rsync missing), was caught by itself and reverted, and nothing was committed |
| 2026-11-21 | ab084 | Sonnet | implementer | P1-14, P3-4 (redo) | 1 | needs fix | review acc45: one Critical, a test gap only (the submission row didn't assert `interrupted` or the Veo record; the behaviour was correct, probed); malformed records crash instead of printing one line |
| 2026-11-21 | acc45 | Opus | reviewer | P1-14, P3-4 (redo) | 1 | success | all state-table rows probed with real signals (deadlock traps 250 runs, last-future 200, C2 100/100); the Critical is a missing assertion; 8 suggestions |
| 2026-12-15 | main | Opus | orchestrator (process) | films/ | — | needs fix | 8078b89 (film sources) was committed without `make check`: 17 ruff errors left the lint gate red on auto/dev for 3 weeks. Fixed without behaviour change (zip strict=False, split statements); 735 passed. Rule already in CLAUDE.md ("must pass before every commit") — it applies to orchestrator commits too |
| 2026-12-15 | — | — | (environment) | all | — | — | 2nd container replacement; all agent commits were on pushed wip/* branches (A8 held); nothing lost |
| 2026-12-15 | a68c6 | Opus | reviewer | P1-14, P3-4 (redo fix round) | 2 | success | ACCEPT: both findings closed and their tests fail on broken variants; 840 real-signal runs, 0 failures; W1 (directory record crashes the write paths) → P1-19; 749 passed |
| 2026-12-15 | ab084 | Sonnet | implementer | P1-14, P3-4 (redo) | 2 (fix) | success | review found no Critical |
| 2026-12-16 | a514e | Opus | reviewer (design + code) | P3-7 r2 | 1 | success | NEEDS FIX: afd95's C1–C3 closed (probed at WORKERS=1 and 4), but C-1: the round's new gate and marker untested, 7/19 mutations survive; W1 two runs of one build defeat the single marker; W2 huge pid traceback; W3 a `running` folder bricks the build; W4 a title newline forges the Outcome; 849 passed |
| 2026-12-16 | acca4 | Sonnet | implementer | P3-7 (redo) | 2 (fix) | needs fix | C-1 above: test helpers written and left unused; the marker design itself works as probed |
| 2026-12-16 | a7c65 | Sonnet | implementer | P3-10 | 1 | pending review | 781 passed, 9 skipped; 30 mutations killed (2 after tightening its own tests); measured client_args vs httpx_client |
| 2026-12-16 | a514e | Opus | design checker | P3-7 r3 spec | 1 | success | GO-with-changes (E1–E8): probed the lock across rename and SIGKILL, 2000 LOCK_NB attempts, an inheritable fd and fork holding the lock for an orphan, lockf's failure modes, a FIFO hanging copy. My spec missed child-process inheritance, non-regular entries and lockless disks |
| 2026-12-16 | a4d3f | Haiku | adversary | P3-10 | 1 | success | 3 findings, all real: same-second same-pid restart overwrites a recording; a killed write leaves a `*.partial-…json` half file that a `*.json` glob takes; the import-time Anthropic client stays hooked under an exported RECORD_LIVE=1. No secret leak found |
| 2026-12-16 | a5ebc | Opus | reviewer | P3-10 | 1 | success (missed; A9) | NEEDS FIX for W1 only: the contract test's secret guard prints the real key on failure and reads keys outside config.py; 13-shape leak sweep found no leak (MIME-wrapped base64 the one gap); 32 mutations, 25 killed, 4 real test gaps; 781 passed |
| 2026-12-16 | a7c65 | Sonnet | implementer | P3-10 | 1 | needs fix | W1 above and the adversary's 3 sequences |
| 2026-12-16 | a5ebc | Opus | design checker | P3-10 fix spec | 1 | success | GO-with-changes E1–E6: my W1 test would itself have printed real .env keys on a regression (config holds them in make check); os.link inside atomic_output works only by accident; conftest-import variant would turn off a recording smoke |
| 2026-12-16 | a7c65 | Sonnet | implementer | P3-10 | 2 (fix) | success | all must-fix and E1–E6 closed with tests; 17 mutations killed; 800 passed |
| 2026-12-16 | a5ebc | Opus | reviewer | P3-10 fix round | 2 | success | ACCEPT: 15/16 own mutations killed (the survivor equivalent); adversary tests fail on old code; no test can print a real key; 800 passed |
| 2026-12-16 | a19b9 | Sonnet | implementer | P3-7 r3 | 3 (fix) | success | every state-table row and E1–E8 tested; 50 mutations killed after fixing a hole in its own test; one sound deviation (LOCK_SH); 1063 passed |
| 2026-12-16 | a514e | Opus | reviewer | P3-7 r3 | 2 | success | ACCEPT: 13 own mutations killed; races pass at both worker counts; merge leaves P3-4 unchanged; 1063 passed |
| 2026-12-16 | af48b | Sonnet | implementer | P3-9 | 1 | needs fix | adversary a34bb's adv_1: a failed write of `off` lets a later no-flag run buy Veo (a spec gap: the spec had no such row); 84 tests, 23 mutations killed; 1212 passed |
| 2026-12-16 | a34bb | Haiku | adversary | P3-9 | 1 | success | 1 real finding (adv_1, above), though its test asserted an unattainable invariant; hand edits (10 forms) and a symlinked record both held |
| 2026-12-16 | a0827 | Opus | reviewer | P3-9 | 1 | success (missed) | ACCEPT, no Critical; 19 mutations killed (4 crashed on first patterns, rerun unique: checked by the orchestrator); confirmed the test-order leak on base (→ P1-21); missed adv_1 (A9) |
| 2026-12-16 | main | Opus | orchestrator (spec) | P3-9 (2026-10-26 spec) | — | needs fix | no row for "the record write fails"; adv_1 found it |
| 2026-12-16 | a638b | Opus | design checker | P3-9 fix spec | 1 | success | GO with E1–E9: my row 1 said "before the script stage" (it's inside it); a missing row 1b (`--ai-video` write fails); an atomic-replace variant; the handler must catch only RecordNotSaved |
| 2026-12-16 | af48b | Sonnet | implementer | P3-9 | 2 (fix) | success (orchestrator-reviewed) | all rows and E1–E9 tested; 12 mutations killed; 2 sound deviations (fixture alias for ruff F811; a round-1 pinned test now expects exit 1); 1237 passed |
| 2026-12-16 | main | Opus | orchestrator (process) | BACKLOG | — | needs fix | 112ed97 reused P1-19; renumbered P1-20. Also: my P3-9 review prompt asked for a full suite against reviewer.md:39 |
| 2026-12-16 | main | Opus | (analysis) | — | — | — | triggers: Opus reviewer/design-checker success streak, Haiku adversary ×3, orchestrator needs fix ×3 → A9 |
| 2026-12-16 | a8e57 | Opus | design checker | P3-8 | 1 | success | GO-with-changes E1–E10 (one usage-limit stop, resumed): my spec keyed levels by narration name (shared between scenes), assumed a "retime" double count that no path makes, put duration in the wrong unit, and named providers that don't match the ledger |
| 2026-12-16 | main | Opus | orchestrator (spec) | P3-8 | — | needs fix | the 4 spec errors above, all caught at the design check; none reached code |
| 2026-12-16 | ab466 | Sonnet | implementer | P3-8 | 1 | success | no Critical; 62 tests, 24 mutations killed; 12 deviations, all accepted; it refused to force-push a squash (auto mode) and said so; its first suite failed 36 signal tests from a nohup launch, which it diagnosed and reran |
| 2026-12-16 | acdb0 | Opus | reviewer | P3-8 | 1 | success | ACCEPT: D9 probed byte-identical (3 observer modes × 3 clip kinds × fresh/kept); real SIGINT through the observer and the estimate; 18 own mutations, 5 survived → W1, W2, S1, S2 |
| 2026-12-16 | main | Opus | orchestrator (spec) | P3-8 fix 1 | — | needs fix | the S2 row was wrong (no `margin` key, not None); the W1b case killed nothing; the NaN test would have passed under its own mutation (`json.loads` accepts NaN) |
| 2026-12-16 | acdb0 | Opus | design checker | P3-8 fix 1 | 2 | success | GO-with-changes E1–E4: the 3 test weaknesses above, plus S1's boundary cases |
| 2026-12-16 | ab466 | Sonnet | implementer | P3-8 | 2 (fix) | success (orchestrator-reviewed) | 15 tests, 6 mutations killed, no deviations; 1314 passed |
| 2026-12-16 | a8187 | Opus | design checker | P1-17/21/22 spec | 1 | success | GO-with-changes E1–E7: ran row 5 (reverse file order) on base, only the two known leaks; my planned end-of-test assert could not pass; the `_run` mutation would survive row 2 |
| 2026-12-16 | main | Opus | orchestrator (spec) | P1-17/21/22 | — | needs fix | a stale line number (run_report.py:43, read before P3-8 moved it to :51; against my own A9-addendum rule) and the impossible assert above |
| 2026-12-16 | a8caa | Sonnet | implementer | P1-17/21/22 | 1 | success (orchestrator-reviewed) | 16 tests, 5 mutations killed; one usage-limit stop, resumed with nothing lost; 1330 passed; row 5 run by the orchestrator: 1330 passed in reverse order |
| 2026-12-16 | ad90f | Opus | design checker | P1-20 | 1 | success | GO-with-changes E1–E9: a FIFO hangs every record reader and writer (probed); the writers re-read through the readers; lstat would refuse a valid link; brief.key's silent "no brief" (→ P1-23); my non-UTF-8 style cell was wrong |
| 2026-12-16 | main | Opus | orchestrator (spec) | P1-20 | — | needs fix | the non-UTF-8 style cell and the "nothing made" claim above; then in fix 1, my new refusal text told people to write into the odd file (blocks on a FIFO, writes through a link) |
| 2026-12-16 | aa8f8 | Sonnet | implementer | P1-20 | 1 | success | 84 tests, 21 mutations killed; one usage-limit stop, resumed, nothing lost; it found its own timeout was an OSError that a reader swallowed (a surviving mutant) and fixed it |
| 2026-12-16 | a5fa5 | Haiku | adversary | P1-20 | 1 | success | (a) a real finding: the refusal sent the person to the deletion that turns Veo on, unsaid; it named the observable to change (adversary.md A9 rule, followed); (b), (c) held |
| 2026-12-16 | a272d | Opus | reviewer | P1-20 | 1 | success | ACCEPT with C1 from before the diff: a link to a matching record is never rewritten, so another build's later change buys Veo (reproduced, 2 clips); S1 TOCTOU swap hangs; 3 test gaps |
| 2026-12-16 | a272d | Opus | design checker | P1-20 fix 1 | 2 | success | GO-with-changes E1–E6: my "write off into it" would block on a FIFO or write through a link; the swap test must prove it hits the window |
| 2026-12-16 | aa8f8 | Sonnet | implementer | P1-20 | 2 (fix) | success | 36 tests; 33 mutations killed, 2 equivalents reported as such, not claimed; 1434 passed |
| 2026-12-16 | a272d | Opus | reviewer | P1-20 fix 1 | 3 | success | ACCEPT: the link matrix (7 rows, with a flip after each) shows C1 closed; both equivalents confirmed; no descriptor leak |
| 2026-12-16 | a0889 | Opus | design checker | P1-23 | 1 | success | GO-with-changes E1–E8, Critical found by probe: my row 10 way out ("delete brief.key, rerun with --brief") is refused today, and that refusal's advice stamps "none", the very wrong content; the early check must precede the `--brief` read (a FIFO hangs there); a first run with odd records makes 5 paid calls before a traceback |
| 2026-12-16 | main | Opus | orchestrator (spec) | P1-23 | — | needs fix | I wrote the "do what the message says" row (Addendum 2) but asserted its outcome without running it. The row is only worth something when it is probed; design checks now get it as an explicit question |
| 2026-12-16 | ac62a | Sonnet | implementer | P1-23 | 1 | needs fix | review C1 (the restore command could bless a stale brief.md) and the adversary's 3 sequences; the root cause was a spec gap (mine), not the code |
| 2026-12-16 | a0796 | Haiku | adversary | P1-23 | 1 | success | 3 of 3 real: a crash in the outline call stamps "none" (an older gap); an unquoted command under a folder with a space; E1's "delete brief.md" way out drops a real brief |
| 2026-12-16 | a0bc8 | Opus | reviewer | P1-23 | 1 | success | NEEDS FIX: C1 reproduced (chapters written with the wrong brief after following the printed command); W1; 17 mutations |
| 2026-12-16 | main | Opus | orchestrator (spec) | P1-23 | — | needs fix | my spec (and the design check's E1, which I accepted) offered "delete brief.md", and assumed brief.md and brief.key always agree; both broken by sequences no one ran |
| 2026-12-16 | a0bc8 | Opus | design checker | P1-23 fix 1 | 2 | success | GO-with-changes E1–E7: ran each person-follows-the-message row; row 6 was false (its refusal overwrote the evidence, and its advice looped); the keep happened only on a changed stamp; scenario 8 changes D23 |
| 2026-12-16 | ac62a | Sonnet | implementer | P1-23 | 2 (fix) | success | 34 tests, 17 mutations killed; pinned-test changes each with a reason; 1615 passed |
| 2026-12-16 | a0bc8 | Opus | reviewer | P1-23 fix 1 | 3 | success | ACCEPT: C1 closed (probe B run the other way round); 11 own mutations, 3 survived (1 equivalent, 2 test gaps → P1-24) |
| 2026-12-16 | main | Opus | orchestrator (process) | P1-23 acceptance | — | needs fix | started `make check` with `&` in a foreground shell (the hazard I had warned the implementers about); stopped it after checking the processes were mine, and reran it in the background properly |
| 2026-12-16 | a0bc8 | Opus | design checker | P1-24 | 4 | success | GO-with-changes E1–E3: ran the new way out as printed (it works); a dangling link was hidden by glob; the N10 test as specced might not kill its mutant |
| 2026-12-16 | ac62a | Sonnet | implementer | P1-24 | 1 | success (orchestrator-reviewed) | 10 tests, 7 mutations killed; swapped glob for iterdir so E2's dangling link is reachable (sound: the same folders in the same order); 1625 passed |
| 2026-12-16 | afcf4 | Opus | design checker | P1-16 | 1 | success | GO-with-changes E1–E8: a fifth leaking site (a tail cut, manim_agent:92) that my grep missed; a no-key test can't tell the right fix from a crashing one; pytest echoes captured output on failure |
| 2026-12-16 | main | Opus | orchestrator (spec) | P1-16 | — | needs fix | my site grep matched only `[:N]` and missed `[-N:]`; I wrote the regex from the BACKLOG's wording, not from the shapes a cut can take |
| 2026-12-17 | a1a43 | Sonnet | implementer | P1-16 | 1 | success | 72 tests, 22 mutations killed plus 9 pins; found a whole-key leak into a Claude prompt (manim :120) that the spec under-described |
| 2026-12-17 | a1a5b | Opus | reviewer | P1-16 | 1 | success | ACCEPT: W1 (utils.run cuts stderr before redact; probed: 10 chars); every route to a Claude prompt checked; 17 own mutations |
| 2026-12-17 | main | Opus | orchestrator (spec) | P1-16 fix 1 | — | needs fix | I wrote "longest_run misses a run at the end" as today's behaviour from the reviewer's note that a MUTANT survived; the probe says the real code finds it |
| 2026-12-17 | a1a5b | Opus | design checker | P1-16 fix 1 | 2 | success | GO-with-changes E1–E4: corrected my S1 claim; the key must travel by env var, not in the `-c` source |
| 2026-12-17 | a1a43 | Sonnet | implementer | P1-16 | 2 (fix) | success (orchestrator-reviewed) | 5 tests, 7 mutations killed; 1702 passed |
| 2026-12-17 | a9208 | Opus | design checker | P1-15/P1-18 | 1 | success | GO-with-changes E1–E11; Critical E1: the container's loopback HTTPS proxy would let a real request out past a "loopback is fine" rule (probed with real httpx); a fourth hand-copied guard; a whole-suite prototype run caught nothing |
| 2026-12-17 | main | Opus | orchestrator (spec) | P1-15/P1-18 | — | needs fix | I treated loopback as safe without checking how this environment reaches the network (through a loopback proxy); I missed pilot_world's guard (I grepped for `socket.socket.connect` in test_*.py only) |
| 2026-12-17 | a16e0 | Sonnet | implementer | P1-15/P1-18 | 1 | needs fix | review C1: the scanner missed two spellings of `google.genai.client.Client` that the BACKLOG names; 33 mutations killed; the backstop caught no existing test; one usage-limit stop |
| 2026-12-17 | a7aae | Opus | reviewer | P1-15/P1-18 | 1 | success | NEEDS FIX for C1 only: tried every route off-host in this container (the proxy as 127.0.0.1, 127.0.0.2 and localhost; socks; NO_PROXY going direct), and all were refused; 16 own mutations, 2 survivors → S1 |
| 2026-12-17 | a7aae | Opus | design checker | P1-15 fix 1 | 2 | success | GO-with-changes E1–E6: the nodeid comes from a module global (race-free under the GIL); my "nodeid stored" mutation would have survived without a test reading it back |
| 2026-12-30 | a16e0 | Sonnet | implementer | P1-15/P1-18 | 2 (fix) | success (orchestrator-reviewed) | C1, W1, S1, S3 and the docstrings; 7 mutations killed; 1728 passed; a weekly-limit stop of 13 days, resumed with nothing lost |
| 2026-12-17 | aa602 | Opus | design checker | P1-25 | 1 | success | GO-with-changes E1–E7: installing the hook inside main() would silently disable pytest's thread check for every later test (probed); a hook that raises makes Python print the original traceback unredacted; my facts about make_pilot's catches were wrong |
| 2026-12-30 | a9b52 | Sonnet | implementer | P1-25 | 1 | success | 52 tests; every mutation killed (it added a test when one survived); on base every entry point printed all three fake keys whole; two usage-limit stops, resumed with nothing lost |
| 2026-12-30 | a7892 | Opus | reviewer | P1-25 | 1 | success | ACCEPT: probed recursion in `__str__`, a closed stderr, a 20 MB traceback, false positives over hashes and UUIDs, and every straddle split; W1 (warnings, lastResort, SystemExit text) → P1-26; 15 own mutations, 1 survived |
