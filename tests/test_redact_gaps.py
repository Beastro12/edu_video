"""P1-25: redaction's remaining gaps (hard rule: no key is printed).

Three gaps, none reachable from today's code paths, each of which would print a key if it were:
- an error nothing catches prints Python's own traceback, unredacted: every entry point installs a redacting hook
  (`utils.install_redacting_excepthook`) in its `if __name__ == "__main__":` block, never inside main() (E1);
- a key broken by a line wrap or a literal backslash-n (a repr) escaped redact()'s exact replace (E7);
- a header repr that holds a key (pinned, no change needed).

Rows 1-4 of the spec's state table run each entry point in a SUBPROCESS (E4): the child's environment is built from
scratch (PATH, three FAKE keys, PYTHON_DOTENV_DISABLED=1, a tmp HOME and cwd), never copied from os.environ, and the
error is injected by a tiny driver that patches one call and then `runpy.run_path(..., run_name="__main__")`s the real
script. Rules (hard rule; the P1-16 patterns): FAKE keys only, never `.env`; the child's output is taken before any
check and the verdict is a COUNT of 8-character runs of the keys, computed outside any `assert`, so a failure never
echoes a key; each test also asserts `***` is present (redaction ran), not just that the key is absent."""
import ast
import logging
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
import warnings
from pathlib import Path

import httpx
import pytest
from test_veo_record import film_fixture  # noqa: F401  (the `film` fixture)

import config
import pipeline
import utils

ROOT = Path(__file__).resolve().parents[1]

# Fakes of real length (108, 51, 39), each from its own alphabet so no 8-character run of one is in another.
FAKE = {
    "ANTHROPIC_API_KEY": "sk-ant-api03-" + "Qx7Lm2Vb9Ka4Zt1Nc8Rd5Hf3Jg6Ws0YeUp" * 3,
    "ELEVENLABS_API_KEY": "sk_" + "0f1e2d3c4b5a69788796a5b4c3d2e1f0" + "9a8b7c6d5e4f3a2b1c",
    "GOOGLE_API_KEY": "AIza" + "ZyXwVuTsRqPoNmLkJiHgFeDcBa-_9876543",
}
KEYS = list(FAKE.values())


def runs8(text: str, key: str) -> int:
    """How many 8-character runs of `key` are in `text`: a count, never a character (P3-10's W1 pattern)."""
    return sum(1 for i in range(len(key) - 7) if key[i:i + 8] in text)


def leak_count(text: str) -> int:
    return sum(runs8(text, key) for key in KEYS)


@pytest.fixture
def fake_keys(monkeypatch):
    for name, value in FAKE.items():
        monkeypatch.setattr(config, name, value)


# --- rows 5-10: through redact (in process) -------------------------------------------------------

def redacted(text: str) -> tuple[str, int]:
    out = utils.redact(text)
    return out, leak_count(out)  # computed outside any assert: a failure message holds a count only


def split_at(key: str, gap: str, at: int) -> str:
    return key[:at] + gap + key[at:]


@pytest.mark.parametrize("gap", ["\n", " ", "\n    ", "\t", "\r\n", "  \n  "], ids=["newline", "space", "wrapped-indent", "tab", "crlf", "mixed"])
def test_row5_a_key_split_by_white_space_is_masked(fake_keys, gap):
    leaked, masked = 0, 0
    for key in KEYS:
        for at in (1, 9, len(key) // 2, len(key) - 1):
            out, n = redacted(f"403 from the provider: {split_at(key, gap, at)} (rate limited)")
            leaked += n
            masked += "***" in out
    assert leaked == 0, f"{leaked} 8-character runs of a key survived a split by {gap!r}"
    assert masked == 4 * len(KEYS), "every split key was replaced by ***"


@pytest.mark.parametrize("gap", ["\\n", "\\r\\n", "\\t", "\\n\\n", " \\n "], ids=["lit-n", "lit-rn", "lit-t", "lit-nn", "lit-mixed"])
def test_row6_a_key_split_by_a_literal_escape_is_masked(fake_keys, gap):
    leaked, masked = 0, 0
    for key in KEYS:
        for at in (1, 9, len(key) // 2, len(key) - 1):
            out, n = redacted(f"in a repr: {split_at(key, gap, at)} and again {split_at(key, gap, at)}")
            leaked += n
            masked += "***" in out
    assert leaked == 0, f"{leaked} 8-character runs of a key survived a literal {gap!r}"
    assert masked == 4 * len(KEYS)


def test_row6b_a_repr_of_a_wrapped_key_is_masked(fake_keys):
    leaked = 0
    for key in KEYS:
        leaked += leak_count(utils.redact(repr(split_at(key, "\n", 20))) + utils.redact(str([split_at(key, "\n", 20)])))
    assert leaked == 0, f"{leaked} 8-character runs survived a repr"


def test_row5b_the_whole_key_is_still_replaced_exactly_and_by_the_same_text(fake_keys):
    """The exact replace is unchanged: ***, once per key, nothing else eaten."""
    assert utils.redact(f"a {KEYS[0]} b {KEYS[1]} c {KEYS[2]} d") == "a *** b *** c *** d"
    assert utils.redact(f"x{KEYS[2]}y") == "x***y"


def test_row7_text_without_a_key_is_returned_unchanged_byte_for_byte(fake_keys):
    text = ("Calm narration, 3 keys\nand tabs\t, a literal \\n, sk-ant is the start of a key, AIza too,\r\n"
            "  sk_ and more   white   space\n\n" + "s k - a n t " * 50 + "\u00e4\u00f6 \x00 end")
    out = utils.redact(text)
    assert out == text and out.encode() == text.encode()


def test_row7b_no_keys_configured_changes_nothing(monkeypatch):
    for name in FAKE:
        monkeypatch.setattr(config, name, None)
    text = "anything \n at   all \\n \t"
    assert utils.redact(text) == text
    monkeypatch.setattr(config, "GOOGLE_API_KEY", "")
    assert utils.redact(text) == text


def test_row8_a_key_under_8_characters_is_replaced_only_by_exact_text(monkeypatch):
    for name in FAKE:
        monkeypatch.setattr(config, name, None)
    monkeypatch.setattr(config, "GOOGLE_API_KEY", "abc1234")  # 7 characters
    prose = "a b c 1 2 3 4 and a\nb\nc\n1234 and a\\nb\\nc1234 plus abc1234 end"
    out = utils.redact(prose)
    assert out == prose.replace("abc1234", "***"), "only the exact text is replaced, ordinary words are left alone"
    monkeypatch.setattr(config, "GOOGLE_API_KEY", "abc12345")  # 8 characters: pattern-matched
    assert utils.redact("abc1\n2345") == "***"


def test_row9_an_httpx_headers_repr_with_a_key_header_is_masked(fake_keys):
    """No change was needed for headers: the repr goes through redact, whole or wrapped."""
    for header, key in (("x-goog-api-key", FAKE["GOOGLE_API_KEY"]), ("xi-api-key", FAKE["ELEVENLABS_API_KEY"]),
                        ("x-api-key", FAKE["ANTHROPIC_API_KEY"])):
        shown = repr(httpx.Headers({header: key, "content-type": "application/json"}))
        wrapped = repr(httpx.Headers({header: split_at(key, "\n", 11)}))
        out = utils.redact(shown) + utils.redact(wrapped)
        n = leak_count(out)
        assert header in out and "***" in out
        assert n == 0, f"{n} 8-character runs of the {header} key survived a Headers repr"


def _adversarial(size: int) -> str:
    return ("s k - a n t " * (size // 12 + 1))[:size]


def test_row10_redact_cost_on_one_megabyte_and_three_keys(fake_keys, capsys):
    base = ("The quick calm narration of a film about the sea, one line after another.\n" * 20000)[:1_000_000]
    cases = {
        "prose": base[:400_000] + KEYS[0] + base[400_000:700_000] + split_at(KEYS[1], "\n", 10) + base[700_000:] + KEYS[2],
        "adversarial": _adversarial(1_000_000),
        "white space": " " * 1_000_000,
        "literal \\n": "\\n" * 500_000,
    }
    lines = []
    worst = 0.0
    for name, text in cases.items():
        utils.redact("warm the pattern cache")
        start = time.perf_counter()
        out = utils.redact(text)
        took = time.perf_counter() - start
        worst = max(worst, took)
        lines.append(f"redact({name}, {len(text)} chars, 3 keys): {took * 1000:.1f} ms")
        assert leak_count(out) == 0
    with capsys.disabled():
        print("\n" + "\n".join(lines))
    assert worst < 1.0, f"redact took {worst * 1000:.0f} ms on 1 MB (limit 1000 ms)"


# --- the hook itself, in process (E2) -------------------------------------------------------------

@pytest.fixture
def hooks(monkeypatch):
    """Everything the install sets (P1-25's three hooks, P1-26's warnings and logging), restored after the test."""
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    monkeypatch.setattr(sys, "unraisablehook", sys.unraisablehook)
    monkeypatch.setattr(warnings, "showwarning", warnings.showwarning)
    monkeypatch.setattr(logging, "raiseExceptions", logging.raiseExceptions)
    monkeypatch.setattr(logging.lastResort, "formatter", logging.lastResort.formatter)


def test_install_sets_all_three_hooks_and_is_idempotent(hooks):
    utils.install_redacting_excepthook()
    first = (sys.excepthook, threading.excepthook, sys.unraisablehook)
    utils.install_redacting_excepthook()
    assert (sys.excepthook, threading.excepthook, sys.unraisablehook) == first
    assert sys.excepthook is utils._redacting_excepthook and threading.excepthook is utils._redacting_threading_hook
    assert sys.unraisablehook is utils._redacting_unraisablehook


def test_e1_no_test_session_has_the_hook_installed_by_a_main():
    """E1: pytest sets threading.excepthook once for the session; a main() that replaced it would silently disable
    pytest's unhandled-thread check for every later test. (Checked statically, below, for every entry point.)"""
    assert threading.excepthook is not utils._redacting_threading_hook
    assert sys.excepthook is not utils._redacting_excepthook


ENTRY_POINTS = ["pipeline.py", "scripts/preflight.py", "scripts/make_pilot.py", "qa.py"]


def _calls_install(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Call) and ast.unparse(n.func).endswith("install_redacting_excepthook")
               for n in ast.walk(node))


@pytest.mark.parametrize("script", ENTRY_POINTS)
def test_e1_the_hook_is_installed_in_the_main_block_before_main_and_never_inside_main(script):
    tree = ast.parse((ROOT / script).read_text())
    block = next(n for n in tree.body if isinstance(n, ast.If) and ast.unparse(n.test).replace("'", '"') == '__name__ == "__main__"')
    installs = [i for i, stmt in enumerate(block.body) if _calls_install(stmt)]
    mains = [i for i, stmt in enumerate(block.body) if "main(" in ast.unparse(stmt)]
    assert installs and mains and installs[0] < mains[0], f"{script}: the hook goes before main() in the __main__ block"
    inside = [f.name for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and _calls_install(f)]
    assert inside == [], f"{script}: the hook is installed inside {inside}, which tests run in process (E1)"


def _run_hook(hook, *args, redact_raises: bool = False, monkeypatch=None):
    if redact_raises:
        def broken(text):
            raise ValueError("redaction broke")
        monkeypatch.setattr(utils, "redact", broken)
    return hook(*args)


def test_e2_the_excepthook_never_raises_and_writes_only_a_type_name_when_redaction_fails(fake_keys, monkeypatch, capsys):
    try:
        raise RuntimeError("403 " + KEYS[0])
    except RuntimeError as e:
        info = (type(e), e, e.__traceback__)
    _run_hook(utils._redacting_excepthook, *info, redact_raises=True, monkeypatch=monkeypatch)
    err = capsys.readouterr().err
    n = leak_count(err)
    assert "RuntimeError" in err and "withheld" in err
    assert n == 0, f"{n} 8-character runs of a key in the fallback text"


def test_e2_the_thread_and_unraisable_hooks_never_raise_either(fake_keys, monkeypatch, capsys):
    try:
        raise RuntimeError("403 " + KEYS[1])
    except RuntimeError as e:
        args = threading.ExceptHookArgs((type(e), e, e.__traceback__, threading.current_thread()))
        unraisable = type("U", (), {"exc_type": type(e), "exc_value": e, "exc_traceback": e.__traceback__,
                                    "err_msg": "Exception ignored in", "object": KEYS[2]})()
    monkeypatch.setattr(utils, "redact", lambda text: (_ for _ in ()).throw(ValueError("redaction broke")))
    utils._redacting_threading_hook(args)
    utils._redacting_unraisablehook(unraisable)
    err = capsys.readouterr().err
    n = leak_count(err)
    assert err.count("withheld") == 2 and "RuntimeError" in err
    assert n == 0, f"{n} 8-character runs of a key in the fallback text"


def test_e2_a_thread_that_exits_is_not_an_error(fake_keys, capsys):
    args = threading.ExceptHookArgs((SystemExit, SystemExit(0), None, threading.current_thread()))
    utils._redacting_threading_hook(args)
    assert capsys.readouterr().err == ""


def test_e2_a_closed_stderr_does_not_make_the_hook_raise(fake_keys, monkeypatch):
    class Closed:
        def write(self, text):
            raise ValueError("I/O operation on closed file")

        def flush(self):
            raise ValueError("I/O operation on closed file")

    monkeypatch.setattr(sys, "stderr", Closed())
    utils._redacting_excepthook(RuntimeError, RuntimeError(KEYS[0]), None)


# --- rows 1-4: each entry point, in a subprocess ---------------------------------------------------

DRIVER = textwrap.dedent('''
    """Test driver (P1-25 E4): patch ONE call, then run the real script as __main__."""
    import argparse
    import os
    import runpy
    import sys
    import threading

    root, script, mode, where = sys.argv[1:5]
    sys.path.insert(0, root)
    sys.argv = [script] + sys.argv[5:]
    import utils

    KEYS = [os.environ[k] for k in ("ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY", "GOOGLE_API_KEY")]
    TEXT = "403 key=" + KEYS[2] + " xi=" + KEYS[1] + " sk=" + KEYS[0]


    class Boom:
        def __del__(self):
            raise RuntimeError("ignored " + TEXT)


    def trip(*a, **k):
        if mode == "raise":
            raise RuntimeError(TEXT)
        if mode == "raise-redact-broken":
            utils.redact = lambda text: (_ for _ in ()).throw(ValueError("redaction broke"))
            raise RuntimeError(TEXT)
        if mode == "refusal":  # make_pilot's own Refusal class: run_path's temporary __main__ holds it
            raise sys.modules["__main__"].Refusal(TEXT)
        if mode == "oserror":
            raise OSError(TEXT)
        if mode == "kbi":
            raise KeyboardInterrupt(TEXT)
        if mode == "thread":
            t = threading.Thread(target=lambda: (_ for _ in ()).throw(RuntimeError("thread " + TEXT)))
            t.start()
            t.join()
        if mode == "unraisable":
            Boom()
        raise SystemExit(0)


    if where == "parse":
        argparse.ArgumentParser.parse_args = trip
    else:
        setattr(utils, where, trip)
    runpy.run_path(script, run_name="__main__")
''')

# script -> (where the driver injects, the script's arguments)
ENTRY = {
    "pipeline.py": ("parse", ["x"]),
    "scripts/preflight.py": ("parse", []),
    "scripts/make_pilot.py": ("parse", ["copy", "a", "b"]),
    "qa.py": ("load_json", ["nothing.mp4"]),
}


def run_entry(tmp_path, script, mode, where=None, args=None):
    """(returncode, stdout + stderr) of the real script with an error injected; the child's env is built from scratch."""
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {"PATH": os.environ["PATH"], "PYTHON_DOTENV_DISABLED": "1", "HOME": str(home),
           "PYTHONDONTWRITEBYTECODE": "1", **FAKE}
    where = where or ENTRY[script][0]
    args = ENTRY[script][1] if args is None else args
    cwd = tmp_path / "cwd"
    cwd.mkdir(exist_ok=True)
    done = subprocess.run([sys.executable, str(driver), str(ROOT), str(ROOT / script), mode, where, *args], env=env, cwd=cwd,
                          capture_output=True, text=True, timeout=120)
    return done.returncode, done.stdout, done.stderr


@pytest.mark.parametrize("script", ENTRY)
def test_row1_2_an_uncaught_error_with_keys_prints_no_key_and_exits_1(tmp_path, script):
    code, out, err = run_entry(tmp_path, script, "raise")
    n = leak_count(out + err)
    masked = "***" in err
    traced = "RuntimeError" in err and "Traceback" in err
    assert n == 0, f"{script}: {n} 8-character runs of a key on the output"
    assert masked and traced, f"{script}: the redacted traceback is on stderr (redaction ran)"
    assert code == 1, f"{script}: exit status {code}, not 1"


@pytest.mark.parametrize("script", ENTRY)
def test_row3_an_error_in_a_worker_thread_prints_no_key(tmp_path, script):
    code, out, err = run_entry(tmp_path, script, "thread")
    n = leak_count(out + err)
    assert n == 0, f"{script}: {n} 8-character runs of a key on the output"
    assert "***" in err and "Exception in thread" in err and "RuntimeError" in err
    assert code == 0, f"{script}: a thread's error does not change the exit status (got {code})"


@pytest.mark.parametrize("script", ENTRY)
def test_e5_an_ignored_exception_prints_no_key(tmp_path, script):
    code, out, err = run_entry(tmp_path, script, "unraisable")
    n = leak_count(out + err)
    assert n == 0, f"{script}: {n} 8-character runs of a key on the output"
    assert "***" in err and "Exception ignored" in err
    assert code == 0


@pytest.mark.parametrize("script", ENTRY)
def test_row4_a_keyboard_interrupt_keeps_the_sigint_exit_status_and_prints_no_key(tmp_path, script):
    code, out, err = run_entry(tmp_path, script, "kbi")
    n = leak_count(out + err)
    assert n == 0, f"{script}: {n} 8-character runs of a key on the output"
    assert "***" in err and "KeyboardInterrupt" in err
    assert code == -signal.SIGINT, f"{script}: exit status {code}, not killed by SIGINT (E3: never 1)"


def test_row4_make_pilot_raised_inside_its_try_is_130_and_redacted(tmp_path):
    code, out, err = run_entry(tmp_path, "scripts/make_pilot.py", "kbi", where="slugify")
    n = leak_count(out + err)
    assert n == 0, f"{n} 8-character runs of a key on the output"
    assert "interrupted" in err
    assert code == 130, f"exit status {code}, not 130 (E3)"


def test_e5_make_pilot_prints_an_oserror_through_redact(tmp_path):
    code, out, err = run_entry(tmp_path, "scripts/make_pilot.py", "oserror", where="slugify")
    n = leak_count(out + err)
    assert n == 0, f"{n} 8-character runs of a key on the output"
    assert "stopped by OSError" in err and "***" in err
    assert code == 1


def test_e5_make_pilot_prints_a_refusal_through_redact(tmp_path):
    code, out, err = run_entry(tmp_path, "scripts/make_pilot.py", "refusal", where="slugify")
    n = leak_count(out + err)
    assert n == 0, f"{n} 8-character runs of a key on the output"
    assert "make_pilot.py:" in err and "***" in err
    assert code == 2


@pytest.mark.parametrize("script", ENTRY)
def test_e2_when_redaction_itself_fails_the_hook_writes_a_type_name_not_the_original_traceback(tmp_path, script):
    code, out, err = run_entry(tmp_path, script, "raise-redact-broken")
    n = leak_count(out + err)
    assert n == 0, f"{script}: {n} 8-character runs of a key on the output"
    assert "RuntimeError (traceback withheld" in err
    assert code == 1


# --- E5: the two prints that bypassed redact ---------------------------------------------------------

def test_e5_pipeline_prints_a_record_error_through_redact(film, capsys, monkeypatch):
    """pipeline.main's own catch (RecordNotSaved, ...) printed `e` raw; the OSError text can hold a provider's."""
    real = pipeline._write_text
    for name, value in FAKE.items():
        monkeypatch.setattr(config, name, value)

    def write(path, text):
        if Path(path).name == config.VEO_FILE:
            raise OSError("disk full: " + FAKE["GOOGLE_API_KEY"])
        return real(path, text)

    monkeypatch.setattr(pipeline, "_write_text", write)
    with pytest.raises(SystemExit) as stop:
        film.run("--no-ai-video")
    captured = capsys.readouterr()
    n = leak_count(captured.out + captured.err)
    masked = "***" in captured.err and "NOT saved" in captured.err
    assert stop.value.code == 1 and masked
    assert n == 0, f"{n} 8-character runs of a key on the output"

