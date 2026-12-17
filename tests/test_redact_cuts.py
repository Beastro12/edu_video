"""P1-16: error text is redacted BEFORE it is cut, everywhere (DECISIONS "Redact, then cut"; hard rule: no key is printed).

`log()` redacts the whole message, but a site that cut first (`str(e)[:100]`) handed it half a key: a key that
straddles the cut is no longer whole, so `redact()`'s exact replace missed it and its first characters printed.

Two kinds of test:
- an AST rule over the product code (every .py outside tests/) that flags a cut of raw text, with a self-test of what
  it flags, allows and knowingly misses (E3, E4);
- a leak test per site, through the real caller with fakes, with ALL THREE keys set (E5): the error text puts a fake
  key across the cut, and what was printed is checked for any 8-character run of the key.

Rules for the leak tests (hard rule; E6, E7): FAKE keys only, never `.env`. The output is taken out of pytest's capture
with `capsys.readouterr()` BEFORE it is checked, and nothing is printed afterwards (pytest echoes captured stdout when a
test fails). The verdict is computed outside any `assert`, and a hit fails with a message that holds a count, never a
character (P3-10's W1 pattern). Each driven call runs inside a guard that records the TYPE of what it raised, so a site
that crashes with a key set fails the test, with no traceback that could hold the key (E6)."""
import ast
import os
import re
import string
import subprocess
import sys
import tokenize
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest

import config
import failures
import ledger
import pipeline
import retries
import run_report
import thumbnail
import utils
from agents import ai_video, image_agent, manim_agent, voice
from scripts import preflight

ROOT = Path(__file__).resolve().parents[1]

# --- the fake keys: 40 characters each, none of them a real key's shape, no character that the fillers below use -------------
FAKE_KEYS = {
    "GOOGLE_API_KEY": "GgleKEY-q1w2e3r4t5y6u7i8o9p0asdfghjklzxc",
    "ANTHROPIC_API_KEY": "AntrKEY_m9n8b7v6c5x4z3l2k1j0hgfdsapoiuyt",
    "ELEVENLABS_API_KEY": "ElevKEY~1qaz2wsx3edc4rfv5tgb6yhn7ujm8ik9",
}
assert all(len(k) == 40 and "." not in k and "," not in k for k in FAKE_KEYS.values())
RUN = 8  # the spec's bar: no run of this many consecutive key characters may appear


@pytest.fixture
def keys(monkeypatch):
    """All three keys set to fakes (E5), so `redact()` knows every one of them."""
    for name, value in FAKE_KEYS.items():
        monkeypatch.setattr(config, name, value)
    return FAKE_KEYS


def head_message(cut: int, key: str, inside: bool = False) -> str:
    """Error text for a cut `[:cut]`: the key starts 10 characters before the cut (so 10 characters of it print if the
    cut comes first), or, `inside`, ends well within it."""
    return "." * 5 + key + "," * 200 if inside else "." * (cut - 10) + key + " tail"


def tail_message(key: str, cut: int = 200, inside: bool = False) -> str:
    """Error text for a cut `[-cut:]`: the key starts 34 characters before the window, ending 10 inside it."""
    return "err " + key + "," * 50 if inside else "err " + key + "," * (cut - 10)


def longest_run(text: str, key: str) -> int:
    """The longest stretch of `key` found in `text`: a count, never characters."""
    longest = 0
    for i in range(len(key)):
        j = i + max(longest, 1)
        while j <= len(key) and key[i:j] in text:
            longest = j - i
            j += 1
    return longest


def guarded(call):
    """(result, raised-type-name-or-None): a raise is recorded by type, so no traceback holding a key reaches pytest."""
    try:
        return call(), None
    except Exception as e:  # noqa: BLE001
        return e, type(e).__name__


def verdict(site: str, texts, key: str, raised: str | None = None, masked: bool | None = None,
            expect_raise: str | None = None) -> None:
    """Fail, with a message that holds a count and no character, if any of `texts` holds a RUN-long run of `key`.
    The hits are computed here, outside any assert."""
    longest = max((longest_run(t, key) for t in texts), default=0)
    if raised != expect_raise:
        pytest.fail(f"{site}: raised {raised}, expected {expect_raise}", pytrace=False)
    if longest >= RUN:
        pytest.fail(f"{site}: a part of the key was printed ({longest} characters)", pytrace=False)
    if masked is False:
        pytest.fail(f"{site}: the key wholly inside the cut was not masked", pytrace=False)


def test_longest_run_counts_a_run_at_either_end_of_the_key():
    """The counter the verdict relies on: a run that touches the key's first or last character is found (S1)."""
    key = FAKE_KEYS["GOOGLE_API_KEY"]
    assert longest_run("x " + key[-RUN:], key) == RUN
    assert longest_run(key[:RUN] + " x", key) == RUN
    assert longest_run("x " + key[-RUN:] + key[:3], key) == RUN
    assert longest_run(key, key) == len(key)
    assert longest_run("nothing", key) < 3


def printed(capsys) -> str:
    """Everything the call wrote, taken out of pytest's capture so a failure cannot echo it (E7)."""
    captured = capsys.readouterr()
    return captured.out + captured.err


# --- the six sites (E1, E2): a key across the cut, through the real caller -----------------------------------------------

SCENE = {"id": 1, "visual_type": "ai_video", "concept": "c", "narration": "n", "visual_description": "d"}


@pytest.fixture
def visual_world(keys, monkeypatch, tmp_path):
    """make_visual with every provider faked: Manim and the still both answer, so the fallback chain runs to its end."""
    monkeypatch.setattr(manim_agent, "render_scene", lambda *a, **k: tmp_path / "manim.mp4")
    monkeypatch.setattr(image_agent, "available", lambda: True)
    monkeypatch.setattr(image_agent, "reviewed_still", lambda *a, **k: tmp_path / "still.png")

    def raising(module, name, error):
        def fail(*a, **k):
            raise error
        monkeypatch.setattr(module, name, fail)
    return SimpleNamespace(raising=raising, out=tmp_path)


def run_visual(world, capsys, visual_type, allow_veo=True):
    result, raised = guarded(lambda: pipeline.make_visual({**SCENE, "visual_type": visual_type}, 5.0, world.out, allow_veo))
    return result, raised, printed(capsys)


@pytest.mark.parametrize("inside", [False, True], ids=["across the cut", "inside the cut"])
def test_site_1_the_veo_fallback_line_never_prints_part_of_a_key(visual_world, keys, capsys, inside):
    """pipeline.py, `Veo failed (...)`: [:100]."""
    visual_world.raising(ai_video, "render_scene", RuntimeError(head_message(100, keys["GOOGLE_API_KEY"], inside)))
    result, raised, out = run_visual(visual_world, capsys, "ai_video")
    kind = result[1] if isinstance(result, tuple) else None
    verdict("Veo fallback", [out], keys["GOOGLE_API_KEY"], raised, masked=("***" in out) if inside else None)
    said = "Veo failed" in out  # computed outside the assert: a failing assert would print `out`
    assert kind == "still" and said, "the fallback went on to the still, and said so"


@pytest.mark.parametrize("inside", [False, True], ids=["across the cut", "inside the cut"])
def test_site_2_the_still_review_line_never_prints_part_of_a_key(visual_world, keys, capsys, inside):
    """pipeline.py, `still failed review (...)`: [:120]."""
    visual_world.raising(image_agent, "reviewed_still",
                         image_agent.StillRejected(head_message(120, keys["GOOGLE_API_KEY"], inside)))
    result, raised, out = run_visual(visual_world, capsys, "still")
    kind = result[1] if isinstance(result, tuple) else None
    verdict("still review", [out], keys["GOOGLE_API_KEY"], raised, masked=("***" in out) if inside else None)
    said = "still failed review" in out
    assert kind == "manim" and said, "the fallback went on to Manim, and said so"


@pytest.mark.parametrize("inside", [False, True], ids=["across the cut", "inside the cut"])
def test_site_3_the_image_model_line_never_prints_part_of_a_key(visual_world, keys, capsys, inside):
    """pipeline.py, `image model failed (...)`: [:100]."""
    visual_world.raising(image_agent, "reviewed_still", RuntimeError(head_message(100, keys["GOOGLE_API_KEY"], inside)))
    result, raised, out = run_visual(visual_world, capsys, "still")
    kind = result[1] if isinstance(result, tuple) else None
    verdict("image model", [out], keys["GOOGLE_API_KEY"], raised, masked=("***" in out) if inside else None)
    said = "image model failed" in out
    assert kind == "manim" and said, "the fallback went on to Manim, and said so"


@pytest.mark.parametrize("name", ["GOOGLE_API_KEY", "ELEVENLABS_API_KEY"])
@pytest.mark.parametrize("inside", [False, True], ids=["across the cut", "inside the cut"])
def test_site_4_the_retry_line_never_prints_part_of_a_key(keys, monkeypatch, capsys, name, inside):
    """retries.py, the `retry n/m` line: [:120]. It serves the Veo start and download (Google) and ElevenLabs. The
    Anthropic key never reaches retries.call (its SDK retries inside), but it is set, so a mix-up would show."""
    monkeypatch.setattr(retries.time, "sleep", lambda s: None)
    calls = []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise retries.TransientError(head_message(120, keys[name], inside))
        return "ok"
    result, raised = guarded(lambda: retries.call(flaky, "Veo start"))
    out = printed(capsys)
    verdict("retry line", [out], keys[name], raised, masked=("***" in out) if inside else None)
    said = "retry 1/" in out
    assert result == "ok" and len(calls) == 2 and said, "the retry went on, and said so"


@pytest.fixture
def timing(keys, monkeypatch, tmp_path):
    """_fit_timing with a render much shorter than its scene, and a Claude call that fails with the scripted error."""
    monkeypatch.setattr(manim_agent, "duration", lambda p: 1.0)

    def fails_with(message):
        def text(*a, **k):
            raise RuntimeError(message)
        monkeypatch.setattr(manim_agent, "text", text)
    return SimpleNamespace(fails_with=fails_with, py=tmp_path / "s.py", out=tmp_path)


@pytest.mark.parametrize("inside", [False, True], ids=["across the cut", "inside the cut"])
def test_site_1b_the_manim_retiming_line_never_prints_part_of_a_key(timing, keys, capsys, inside):
    """manim_agent.py `_fit_timing`, `retiming failed (...)`: a TAIL cut, [-200:], of an error that can come from
    the Anthropic call (E1)."""
    timing.fails_with(tail_message(keys["ANTHROPIC_API_KEY"], 200, inside))
    result, raised = guarded(lambda: manim_agent._fit_timing(Path("r.mp4"), 10.0, [], timing.py, timing.out, 7))
    out = printed(capsys)
    verdict("manim retiming", [out], keys["ANTHROPIC_API_KEY"], raised, masked=("***" in out) if inside else None)
    said = "retiming failed" in out
    assert result == Path("r.mp4") and said, "fail-soft: the render we had is kept, and it said so"


@pytest.mark.parametrize("inside", [False, True], ids=["across the cut", "inside the cut"])
def test_site_1c_the_manim_render_error_never_reaches_claude_or_the_exception_with_part_of_a_key(
        keys, monkeypatch, tmp_path, capsys, inside):
    """manim_agent.py `_make`: the render's stderr `[-2500:]` goes into the next prompt to Claude and, after the last
    attempt, into the RuntimeError (E2). It can hold any key the renderer's environment printed."""
    key = keys["ANTHROPIC_API_KEY"]
    sent = []

    def text(system, messages):
        sent.append(messages[-1]["content"])
        return "```python\nfrom manim import *\n```"

    def render(py_file, class_name, media_dir):
        raise RuntimeError(tail_message(key, 2500, inside))
    monkeypatch.setattr(manim_agent, "text", text)
    monkeypatch.setattr(manim_agent, "_render", render)
    monkeypatch.setattr(config, "MAX_MANIM_ATTEMPTS", 2)
    scene = {"id": 3, "concept": "c", "narration": "n", "visual_type": "manim", "visual_description": "d"}
    result, raised = guarded(lambda: manim_agent.render_scene(scene, 5.0, tmp_path))
    out = printed(capsys)
    seen = [*sent, out, str(result)]  # the prompts, the log, and the final RuntimeError's text
    masked = any("***" in t for t in seen) if inside else None
    verdict("manim render error", seen, key, raised, masked=masked, expect_raise="RuntimeError")
    asked_once = len(sent) == 2 and "Rendering failed" in sent[1]
    assert asked_once, "the error went back to Claude once"


# --- the leak test itself fails safely (E7) -----------------------------------------------------------------------------

LEAKING_SITE = """
from test_redact_cuts import FAKE_KEYS, printed, verdict

def test_a_site_that_leaks(capsys):
    key = FAKE_KEYS["GOOGLE_API_KEY"]
    print("the first ten: " + key[:10] + " and more")
    out = printed(capsys)
    verdict("a leaking site", [out], key)
"""


def test_a_failing_leak_test_names_a_count_and_echoes_no_part_of_the_key(tmp_path):
    """Run a leak test against a site that leaks, in a subprocess (as P3-10's W1 does), and look at everything it
    printed. A check that reads stdout without taking it out of capture, or that puts the output into an `assert`'s
    message, would have pytest echo the fragment. The environment carries dummies for the real keys, so nothing the
    child prints can be a real key."""
    (tmp_path / "test_child.py").write_text(LEAKING_SITE)
    dummies = {"ANTHROPIC_API_KEY": "dummy-anthropic-key-0123456789ab", "ELEVENLABS_API_KEY": "dummy-eleven-key-0123456789abcd",
               "GOOGLE_API_KEY": "dummy-google-key-0123456789abcdef"}
    env = {**os.environ, **dummies, "PYTHONPATH": os.pathsep.join([str(ROOT / "tests"), str(ROOT)])}
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(tmp_path),
                           str(tmp_path / "test_child.py")], cwd=tmp_path, capture_output=True, text=True, env=env,
                          timeout=120)
    everything = done.stdout + done.stderr
    echoed = max(longest_run(everything, key) for key in FAKE_KEYS.values())
    failed_with_a_count = done.returncode == 1 and "a part of the key was printed (10 characters)" in everything
    assert failed_with_a_count, "the leak test did not fail the way it should"
    assert echoed < RUN, f"pytest's report echoed {echoed} characters of a key"


def test_the_verdict_fails_on_a_run_a_raise_and_an_unmasked_key():
    """The checker itself: each of its three failures fires, and its message holds a count, never a character."""
    key = FAKE_KEYS["GOOGLE_API_KEY"]
    verdict("quiet", ["nothing here"], key)  # no hit, no raise, no mask asked: passes
    verdict("masked", ["a *** here"], key, masked=True)
    cases = [(dict(texts=["x " + key[5:5 + RUN] + " y"]), "a part of the key was printed (8 characters)"),
             (dict(texts=["x " + key[5:5 + RUN - 1] + " y"], raised="AttributeError"), "raised AttributeError"),
             (dict(texts=[], masked=False), "was not masked")]
    for kwargs, said in cases:
        with pytest.raises(pytest.fail.Exception) as failed:
            verdict("site", key=key, **kwargs)
        message = str(failed.value)
        assert said in message and longest_run(message, key) < RUN, said


def command_failure(keys, monkeypatch, tail: str):
    """utils.run on a real child process that writes `tail` to stderr and fails. The key reaches the child through an
    environment variable, never in the `-c` source: the CommandFailed text starts with the command line, where a key
    in the source would be whole (E2). Returns (the CommandFailed, its type name)."""
    monkeypatch.setenv("P116_FAKE_KEY", keys["ANTHROPIC_API_KEY"])
    code = f"import os, sys; sys.stderr.write({tail!r}.replace('KEY', os.environ['P116_FAKE_KEY'])); sys.exit(1)"
    return guarded(lambda: utils.run([sys.executable, "-c", code]))


def test_site_5_a_failed_command_never_carries_part_of_a_key(keys, monkeypatch, capsys):
    """utils.py `run`: the stderr tail `[-3000:]` goes into the CommandFailed text, which any consumer may read whole
    (Manim's stderr can hold a key). The key starts 10 characters inside the window, so a cut first leaves them (W1)."""
    key = keys["ANTHROPIC_API_KEY"]
    result, raised = command_failure(keys, monkeypatch, "KEY" + "," * 2990)
    out = printed(capsys)
    whole = str(result)
    verdict("failed command", [whole, utils.redact(whole), out], key, raised, expect_raise="CommandFailed")


def test_site_5b_a_key_wholly_inside_the_failed_commands_tail_is_masked(keys, monkeypatch, capsys):
    key = keys["ANTHROPIC_API_KEY"]
    result, raised = command_failure(keys, monkeypatch, "err KEY" + "," * 50)
    out = printed(capsys)
    whole = str(result)
    verdict("failed command, inside", [whole, out], key, raised, masked="***" in whole, expect_raise="CommandFailed")


# --- the sites that were already safe (pinned, rows 6) ------------------------------------------------------------------

def test_voice_errors_never_carry_part_of_a_key(keys, monkeypatch, capsys, tmp_path):
    """voice.py `_buy`: a transient reply (cut 200, raised after the retries) and a refused one (cut 500)."""
    key = keys["ELEVENLABS_API_KEY"]
    monkeypatch.setattr(retries.time, "sleep", lambda s: None)
    for status, cut in ((500, 200), (400, 500)):
        def post(*a, status=status, cut=cut, **k):
            return SimpleNamespace(status_code=status, text=head_message(cut, key), headers={}, content=b"")
        monkeypatch.setattr(voice.requests, "post", post)
        result, raised = guarded(lambda status=status: voice._buy("hello", tmp_path / f"{status}.mp3", 0.01))
        out = printed(capsys)
        verdict(f"voice {status}", [out, str(result)], key, raised,
                expect_raise="TransientError" if status == 500 else "RuntimeError")


def test_failures_json_and_its_messages_never_hold_part_of_a_key(keys, tmp_path, capsys):
    """failures.py: `record` stores redact(...)[:500]; `check` then cuts the stored text to 100."""
    key = keys["GOOGLE_API_KEY"]
    log = failures.Failures(tmp_path / "failures.json")
    log.record("k1", "veo", 1, ValueError(head_message(500 - len("ValueError: "), key)))
    log.record("k2", "veo", 2, ValueError(head_message(100 - len("ValueError: "), key)))
    stored = (tmp_path / "failures.json").read_text()
    raised = {}
    for name in ("k1", "k2"):
        result, raised[name] = guarded(lambda name=name: log.check(name))
        stored += str(result)
    out = printed(capsys)
    verdict("failures.json", [stored, out], key, raised["k1"], expect_raise="FailedEarlier")
    verdict("failures check", [stored, out], key, raised["k2"], expect_raise="FailedEarlier")


def test_thumbnail_reasons_never_hold_part_of_a_key(keys, monkeypatch, capsys, tmp_path):
    """thumbnail.py: the budget reason and the image-model reason (cut 100, in `_picture`), and the skip line (200)."""
    key = keys["GOOGLE_API_KEY"]
    monkeypatch.setattr(image_agent, "available", lambda: True)
    monkeypatch.setattr(thumbnail, "_frame_clip", lambda work: tmp_path / "clip.mp4")
    scene = {"id": "thumbnail", "visual_description": "d"}
    for error in (ledger.BudgetExceeded(head_message(100, key)), RuntimeError(head_message(100, key))):
        def render_still(*a, error=error, **k):
            raise error
        monkeypatch.setattr(image_agent, "render_still", render_still)
        result, raised = guarded(lambda: thumbnail._picture(tmp_path, scene, None))
        out = printed(capsys)
        verdict(f"thumbnail {type(error).__name__}", [out, str(result)], key, raised)

    (tmp_path / "metadata.json").write_text('{"title": "t"}')
    (tmp_path / "script.json").write_text('{"scenes": []}')

    def picture_fails(*a, **k):
        raise RuntimeError(head_message(200, key))
    monkeypatch.setattr(thumbnail, "_picture", picture_fails)
    result, raised = guarded(lambda: thumbnail.make(tmp_path, None))
    out = printed(capsys)
    verdict("thumbnail skip", [out, str(result)], key, raised)
    said = "skipped" in out
    assert said, "the skip line was written"


def test_preflight_lines_never_hold_part_of_a_key(keys):
    key = keys["ANTHROPIC_API_KEY"]
    shown = [preflight.clip(head_message(100, key), 100), preflight.describe(RuntimeError(head_message(300 - len("RuntimeError: "), key)))]
    verdict("preflight", shown, key)


def test_the_run_report_never_holds_part_of_a_key(keys, tmp_path):
    """run_report.py: `_stop` (first line, cut 299), `_line` and `_cell`."""
    key = keys["GOOGLE_API_KEY"]
    run = run_report.Run(tmp_path, "id", "topic", None, None, False)
    run.error = RuntimeError(head_message(299, key))
    shown = [run._stop(), run_report._line(head_message(600, key)), run_report._cell(head_message(200, key))]
    verdict("run report", shown, key)


# --- the AST rule -------------------------------------------------------------------------------------------------------
# A cut of raw text: a slice of str(...) / repr(...), of an attribute `.text`, or of a formatted f-string; or a
# precision that truncates text (f"{e:.100}", "%.100s" % e, "{:.100}".format(e), format(e, ".100"), shorten(...)).
# A slice of a call to redact(...) is the fix. A false positive takes a per-line `# redact-ok: <reason>`.

ALLOW = re.compile(r"#\s*redact-ok:\s*(\S.*)$")
MIN_REASON = 8  # characters, with at least one letter: `# redact-ok: .` explains nothing


def _allows(comment: str) -> bool:
    found = ALLOW.search(comment)
    reason = found.group(1).strip() if found else ""
    return len(reason) >= MIN_REASON and any(c.isalpha() for c in reason)
NUMERIC_TYPES = tuple("eEfFgGn%")
PRECISION = re.compile(r"\.(\d+|\{[^{}]*\})")
PERCENT_PRECISION = re.compile(r"%(\([^)]*\))?[-#0 +]*(\d+|\*)?\.(\d+|\*)[sra]")


def _raw_text(value: ast.AST) -> bool:
    """True for a value that is provider text before redaction: str(...)/repr(...), `.text`, an f-string. A slice of
    any other call, `redact(...)` included, is not: that is what the fix looks like."""
    if isinstance(value, ast.Call):
        return isinstance(value.func, ast.Name) and value.func.id in ("str", "repr")
    return (isinstance(value, ast.Attribute) and value.attr == "text") or isinstance(value, ast.JoinedStr)


def _truncating(spec: str) -> bool:
    """A format spec that cuts text: a precision, with no numeric type to take it (`.2f` is a number, `.100` a cut)."""
    return bool(PRECISION.search(spec)) and not spec.endswith(NUMERIC_TYPES)


def _spec_text(spec: ast.AST | None) -> str | None:
    if spec is None:
        return None
    return "".join(part.value if isinstance(part, ast.Constant) else "{}" for part in spec.values)


def _calls_named(node: ast.Call, name: str) -> bool:
    return (isinstance(node.func, ast.Name) and node.func.id == name) or \
           (isinstance(node.func, ast.Attribute) and node.func.attr == name)


def raw_cuts(tree: ast.AST):
    """(node, what) for each cut of raw text in the tree."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice) and _raw_text(node.value):
            yield node, "a slice of raw text"
        elif isinstance(node, ast.FormattedValue) and _truncating(_spec_text(node.format_spec) or ""):
            yield node, "a precision in an f-string"
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod) and isinstance(node.left, ast.Constant) \
                and isinstance(node.left.value, str) and PERCENT_PRECISION.search(node.left.value):
            yield node, "a precision in a % format"
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format" \
                and isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str):
            specs = [spec for _, _, spec, _ in string.Formatter().parse(node.func.value.value) if spec]
            if any(_truncating(spec) for spec in specs):
                yield node, "a precision in str.format"
        elif isinstance(node, ast.Call) and _calls_named(node, "shorten"):
            yield node, "shorten()"
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "format" \
                and len(node.args) == 2 and isinstance(node.args[1], ast.Constant) \
                and isinstance(node.args[1].value, str) and _truncating(node.args[1].value):
            yield node, "a precision in format()"


def comments_by_line(source: str) -> dict[int, str]:
    return {t.start[0]: t.string for t in tokenize.generate_tokens(StringIO(source).readline) if t.type == tokenize.COMMENT}


def hits(source: str) -> list[tuple[int, str]]:
    """(line, what) of each cut of raw text not allowed by a `# redact-ok: <reason>` on one of its lines. A comment with
    no reason does not allow it."""
    comments = comments_by_line(source)
    found = []
    for node, what in raw_cuts(ast.parse(source)):
        lines = range(node.lineno, (node.end_lineno or node.lineno) + 1)
        if not any(_allows(comments.get(n, "")) for n in lines):
            found.append((node.lineno, what))
    return sorted(set(found))


SKIPPED_DIRS = {"tests", "venv", "build", "node_modules", "__pycache__", "site-packages"}


def product_files() -> list[Path]:
    """Every .py outside tests/, virtualenvs, build output and dot-folders."""
    found = []
    for folder, dirs, names in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if d not in SKIPPED_DIRS and not d.startswith("."))
        found += [Path(folder) / n for n in sorted(names) if n.endswith(".py")]
    return found


def product_hits() -> list[str]:
    return [f"{path.relative_to(ROOT)}:{line}: {what}"
            for path in product_files() for line, what in hits(path.read_text())]


def test_the_product_code_cuts_no_raw_text():
    """Row 8: no hit anywhere in the product code. A hit is named file:line; fix it as redact(...)[:N]."""
    found = product_hits()
    if found:
        pytest.fail("raw text is cut before redact() (write redact(text)[:N], or `# redact-ok: <reason>`):\n"
                    + "\n".join(found), pytrace=False)


def test_the_rule_looks_at_the_product_code_it_is_meant_to_police():
    """A walk that finds nothing would pass the test above for the wrong reason."""
    names = {p.relative_to(ROOT).as_posix() for p in product_files()}
    assert {"pipeline.py", "retries.py", "utils.py", "agents/manim_agent.py", "agents/voice.py", "thumbnail.py",
            "run_report.py", "scripts/preflight.py", "scripts/make_pilot.py"} <= names
    assert not [n for n in names if n.startswith(("tests/", ".venv/"))]


# The six sites as they were at base: row 7, flags 6 (E1, E2).
BASE_SITES = [
    "log(f\"    scene {scene['id']}: Veo failed ({str(e)[:100]}); trying a still\")",
    "log(f\"    scene {scene['id']}: still failed review ({str(e)[:120]}); falling back to Manim\")",
    "log(f\"    scene {scene['id']}: image model failed ({str(e)[:100]}); falling back to Manim\")",
    "log(f\"    {what}: {str(e)[:120]}; retry {retry + 1}/{config.MAX_RETRIES} in {wait:.1f}s\")",
    "log(f\"    scene {scene_id}: retiming failed ({str(e)[-200:]}); keeping the original\")",
    "last_error = str(e)[-2500:]",
]


@pytest.mark.parametrize("line", BASE_SITES)
def test_the_rule_flags_each_of_the_six_sites_as_they_were_at_base(line):
    assert hits(line) == [(1, "a slice of raw text")]


FLAGGED = {
    "str": "a = str(e)[:100]",
    "repr": "a = repr(e)[:100]",
    "str, negative": "a = str(e)[-200:]",
    "str, both bounds": "a = str(e)[10:50]",
    "str(redact(...)) is still a slice of str(...)": "a = str(redact(e))[:100]",
    ".text": "a = r.text[:200]",
    ".text, negative": "a = r.text[-200:]",
    "f-string": "a = f'{e}'[:50]",
    "f-string precision": "a = f'{e:.100}'",
    "f-string precision with a conversion": "a = f'{e!s:.100}'",
    "f-string precision with a width": "a = f'{e:>20.5s}'",
    "f-string dynamic precision": "a = f'{e:.{n}}'",
    "% precision, s": "a = '%.100s' % e",
    "% precision, r": "a = '%.100r' % (e,)",
    "% precision, with a width": "a = '%-20.5s' % e",
    "% precision, named": "a = '%(m).5s' % {'m': e}",
    "str.format precision": "a = '{:.100}'.format(e)",
    "str.format precision, named": "a = '{m:>5.100}'.format(m=e)",
    "format() builtin": "a = format(e, '.100')",
    "textwrap.shorten": "a = textwrap.shorten(str(e), 100)",
    "shorten imported": "a = shorten(str(e), 100)",
}
ALLOWED = {
    "redact then cut": "a = redact(str(e))[:100]",
    "redact then cut, negative": "a = redact(str(e))[-200:]",
    "utils.redact": "a = utils.redact(r.text)[:200]",
    "redact(f-string)": "a = redact(f'{e}')[:100]",
    "a plain index": "a = str(e)[0]",
    "a slice of a name": "a = name[:100]",
    "a slice of a list": "a = lines[:3]",
    "numeric precision in an f-string": "a = f'{x:.2f} {y:.1%} {z:,.3f} {w:10.4e} {v:.3g}'",
    "numeric precision, dynamic": "a = f'{x:.{n}f}'",
    "numeric precision in % format": "a = '%.2f %5.1f' % (x, y)",
    "numeric precision in str.format": "a = '{:.2f}'.format(x)",
    "a width is not a cut": "a = f'{x:>10}' + '%10s' % x + '{:<10}'.format(x)",
    "format() with a numeric spec": "a = format(x, '.2f')",
    "a literal %": "a = '100%.' + '%s' % x",
}
# E4: what the rule still misses, documented so a change to it is a decision. A test that only passes while it misses
# these would be wrong to pin as "good"; it pins the limit so that the docstring above stays true.
KNOWN_MISSES = {
    "a cut through a variable": "msg = str(e)\na = msg[:100]",
    ".args": "a = e.args[0][:100]",
    "a method chain": "a = str(e).splitlines()[0][:80]",
    ".stderr": "a = r.stderr[-3000:]",
    "a sliced call other than str/repr (format_exc)": "a = traceback.format_exc()[-500:]",
    "a sliced call other than str/repr (dumps)": "a = json.dumps(x)[:100]",
    ".content / bytes": "a = r.content[:100]",
}


@pytest.mark.parametrize("name", FLAGGED)
def test_the_rule_flags(name):
    assert hits(FLAGGED[name]), f"not flagged: {name}"


@pytest.mark.parametrize("name", ALLOWED)
def test_the_rule_allows(name):
    assert hits(ALLOWED[name]) == [], f"flagged: {name}"


@pytest.mark.parametrize("name", KNOWN_MISSES)
def test_the_rule_knowingly_misses(name):
    assert hits(KNOWN_MISSES[name]) == [], f"now flagged (update the docs and this table): {name}"


def test_a_redact_ok_comment_allows_a_line_only_with_a_reason():
    assert hits("a = str(path)[:40]  # redact-ok: a file name, never provider text") == []
    assert hits("a = str(path)[:40]") == [(1, "a slice of raw text")]
    assert hits("a = str(path)[:40]  # redact-ok: filename") == [], "eight characters with letters are enough"
    for bare in ("# redact-ok:", "# redact-ok:   ", "# redact-ok", "# redact-okay: fine", "# redact-ok: .",
                 "# redact-ok: 12345678", "# redact-ok: short"):
        assert hits(f"a = str(path)[:40]  {bare}") == [(1, "a slice of raw text")], bare


def test_a_redact_ok_comment_covers_only_the_cut_it_sits_on():
    source = "a = str(path)[:40]  # redact-ok: a file name\nb = str(e)[:100]\n"
    assert hits(source) == [(2, "a slice of raw text")]
    wrapped = "a = (str(path)\n     [:40])  # redact-ok: a file name\n"  # a comment on the last line of the cut counts
    assert hits(wrapped) == []


def test_a_hit_names_its_file_and_line():
    source = "x = 1\n\ny = str(e)[:9]\n"
    assert hits(source) == [(3, "a slice of raw text")]
