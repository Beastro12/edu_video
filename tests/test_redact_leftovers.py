"""P1-26: what the P1-25 review left (none of it reachable from today's code; each would print a key if it were).

- `warnings.showwarning` wrote a warning to stderr unredacted; `logging.lastResort` did the same for a log record when
  no handler is configured; `Handler.handleError` printed a failed record's ARGUMENTS unredacted. The install
  (`utils.install_redacting_excepthook`) now routes all three through redact() (rows 1-3, E1, E2).
- `SystemExit("text")` at the top level is printed by the interpreter itself and never reaches `sys.excepthook`, so
  no hook can redact it: pinned by convention, with an AST rule over the product code (rows 4-6, E3).
- The unraisable hook's object repr is inside redact(): pinned (row 7, S2; kills mutant M7).

Rules (hard rule; the P1-16 and P1-25 patterns): FAKE keys only, never `.env`; subprocess envs are built from scratch
with PYTHON_DOTENV_DISABLED=1; output is taken before any check and the verdict is a COUNT of 8-character runs of the
keys, computed outside any `assert`, so a failure never echoes a key; each test asserts `***` is present too."""
import ast
import logging
import os
import subprocess
import sys
import textwrap
import warnings
from io import StringIO

import pytest
from test_redact_cuts import _allows, comments_by_line, product_files
from test_redact_gaps import FAKE, KEYS, ROOT, leak_count

import config
import utils


@pytest.fixture
def fake_keys(monkeypatch):
    for name, value in FAKE.items():
        monkeypatch.setattr(config, name, value)


@pytest.fixture
def state(monkeypatch):
    """Every global the install touches, restored after the test."""
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(sys, "unraisablehook", sys.unraisablehook)
    monkeypatch.setattr(warnings, "showwarning", warnings.showwarning)
    monkeypatch.setattr(logging, "raiseExceptions", logging.raiseExceptions)
    monkeypatch.setattr(logging.lastResort, "formatter", logging.lastResort.formatter)
    import threading
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)


# --- rows 1 and 2, E1, E2: in a subprocess, through the real entry points -----------------------------------------

DRIVER = textwrap.dedent('''
    """Test driver (P1-26): patch ONE call, then run the real script as __main__ (its hook is installed by then)."""
    import argparse
    import logging
    import os
    import runpy
    import sys
    import warnings

    root, script, mode, where = sys.argv[1:5]
    sys.path.insert(0, root)
    sys.argv = [script] + sys.argv[5:]
    import utils

    KEYS = [os.environ[k] for k in ("ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY", "GOOGLE_API_KEY")]
    TEXT = "403 key=" + KEYS[2] + " xi=" + KEYS[1] + " sk=" + KEYS[0]


    class Odd:
        def __str__(self):
            raise RuntimeError(TEXT)


    class BadStream:  # a stderr whose first write fails: logging's handleError then runs
        def __init__(self, real):
            self.real, self.failed = real, False

        def write(self, text):
            if not self.failed:
                self.failed = True
                raise OSError(28, "no space left")
            return self.real.write(text)

        def flush(self):
            self.real.flush()


    def trip(*a, **k):
        if mode == "warn":
            warnings.warn("slow down: " + TEXT)
        elif mode == "warn-error":
            warnings.simplefilter("error")
            warnings.warn("slow down: " + TEXT)
        elif mode == "warn-file":
            import io
            buf = io.StringIO()
            warnings.showwarning(UserWarning("slow down: " + TEXT), UserWarning, "x.py", 3, file=buf, line="x = 1")
            sys.stderr.write("FILE:" + buf.getvalue())
        elif mode == "log-warning":
            logging.getLogger("httpx").warning("retrying: %s", TEXT)
        elif mode == "log-mismatch":
            logging.getLogger("httpx").warning("an argument no placeholder takes", TEXT)
        elif mode == "log-odd":
            logging.getLogger("httpx").warning("an argument %s", Odd())
        elif mode == "log-write-fails":
            sys.stderr = BadStream(sys.stderr)
            logging.getLogger("httpx").warning("retrying: %s", TEXT)
        raise SystemExit(0)


    if where == "parse":
        argparse.ArgumentParser.parse_args = trip
    else:
        setattr(utils, where, trip)
    runpy.run_path(script, run_name="__main__")
''')

ENTRY = {
    "pipeline.py": ("parse", ["x"]),
    "scripts/preflight.py": ("parse", []),
    "scripts/make_pilot.py": ("parse", ["copy", "a", "b"]),
    "qa.py": ("load_json", ["nothing.mp4"]),
}


def run_entry(tmp_path, script, mode):
    """(returncode, stdout, stderr) of the real script with the driver's mode injected; the env is built from scratch."""
    driver = tmp_path / "driver.py"
    driver.write_text(DRIVER)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    cwd = tmp_path / "cwd"
    cwd.mkdir(exist_ok=True)
    env = {"PATH": os.environ["PATH"], "PYTHON_DOTENV_DISABLED": "1", "HOME": str(home),
           "PYTHONDONTWRITEBYTECODE": "1", **FAKE}
    where, args = ENTRY[script]
    done = subprocess.run([sys.executable, str(driver), str(ROOT), str(ROOT / script), mode, where, *args],
                          env=env, cwd=cwd, capture_output=True, text=True, timeout=120)
    return done.returncode, done.stdout, done.stderr


@pytest.mark.parametrize("script", ENTRY)
def test_row1_a_warning_with_keys_prints_no_key(tmp_path, script):
    code, out, err = run_entry(tmp_path, script, "warn")
    n = leak_count(out + err)
    assert n == 0, f"{script}: {n} 8-character runs of a key on the output"
    assert "***" in err and "UserWarning" in err and "slow down" in err
    assert code == 0


@pytest.mark.parametrize("script", ENTRY)
def test_e2_a_warning_made_an_error_goes_out_through_the_excepthook_redacted_with_exit_1(tmp_path, script):
    code, out, err = run_entry(tmp_path, script, "warn-error")
    n = leak_count(out + err)
    assert n == 0, f"{script}: {n} 8-character runs of a key on the output"
    assert "***" in err and "UserWarning" in err and "Traceback" in err
    assert code == 1


def test_e2_a_file_argument_receives_the_redacted_text_and_line(tmp_path):
    code, out, err = run_entry(tmp_path, "pipeline.py", "warn-file")
    n = leak_count(out + err)
    assert n == 0, f"{n} 8-character runs of a key on the output"
    assert "FILE:" in err and "***" in err and "x = 1" in err, "the file got the text, with the source line"
    assert code == 0


@pytest.mark.parametrize("script", ENTRY)
def test_row2_a_library_logger_warning_with_keys_prints_no_key(tmp_path, script):
    code, out, err = run_entry(tmp_path, script, "log-warning")
    n = leak_count(out + err)
    assert n == 0, f"{script}: {n} 8-character runs of a key on the output"
    assert "***" in err and "retrying" in err
    assert code == 0


@pytest.mark.parametrize("script", ENTRY)
def test_e1_a_record_whose_arguments_do_not_fit_prints_no_key_and_no_logging_error(tmp_path, script):
    code, out, err = run_entry(tmp_path, script, "log-mismatch")
    n = leak_count(out + err)
    assert n == 0, f"{script}: {n} 8-character runs of a key on the output"
    assert "withheld" in err and "Logging error" not in err and "Traceback" not in err
    assert code == 0


def test_e1_a_record_whose_argument_str_raises_prints_no_key(tmp_path):
    code, out, err = run_entry(tmp_path, "pipeline.py", "log-odd")
    n = leak_count(out + err)
    assert n == 0, f"{n} 8-character runs of a key on the output"
    assert "withheld" in err and "Logging error" not in err
    assert code == 0


@pytest.mark.parametrize("script", ENTRY)
def test_e1_a_log_write_that_fails_prints_no_arguments(tmp_path, script):
    """handleError prints `Arguments: (...)` unredacted, whatever the formatter does: raiseExceptions is off."""
    code, out, err = run_entry(tmp_path, script, "log-write-fails")
    n = leak_count(out + err)
    assert n == 0, f"{script}: {n} 8-character runs of a key on the output"
    assert "Logging error" not in err and "Arguments" not in err
    assert code == 0


# --- row 3, 8, E1, E2: in process ----------------------------------------------------------------------------------

class Odd:
    def __str__(self):
        raise RuntimeError(KEYS[0])

    __repr__ = __str__


def test_row3_a_warning_whose_str_raises_is_withheld_and_never_raises(fake_keys, capsys):
    utils._redacting_showwarning(Odd(), UserWarning, "x.py", 1)
    err = capsys.readouterr().err
    n = leak_count(err)
    assert "UserWarning" in err and "withheld" in err
    assert n == 0, f"{n} 8-character runs of a key in the fallback text"


def test_row3_the_formatter_never_raises_and_redacts(fake_keys):
    fmt = utils._RedactingFormatter()
    record = logging.LogRecord("x", logging.WARNING, "f.py", 1, "key %s", (KEYS[1],), None)
    out = fmt.format(record)
    assert "***" in out and leak_count(out) == 0 and out == "key ***"
    broken = logging.LogRecord("x", logging.WARNING, "f.py", 1, "no placeholder", (KEYS[1],), None)
    out = fmt.format(broken)
    assert "withheld" in out and leak_count(out) == 0
    odd = logging.LogRecord("x", logging.WARNING, "f.py", 1, "arg %s", (Odd(),), None)
    out = fmt.format(odd)
    assert "withheld" in out and leak_count(out) == 0


def test_row3_a_record_with_an_exception_is_redacted_in_its_traceback_too(fake_keys):
    try:
        raise RuntimeError("403 " + KEYS[2])
    except RuntimeError:
        record = logging.LogRecord("x", logging.ERROR, "f.py", 1, "failed", None, sys.exc_info())
    out = utils._RedactingFormatter().format(record)
    assert "RuntimeError" in out and "***" in out and leak_count(out) == 0


def test_row3_when_redaction_itself_fails_the_formatter_and_showwarning_do_not_raise(fake_keys, monkeypatch, capsys):
    monkeypatch.setattr(utils, "redact", lambda text: (_ for _ in ()).throw(ValueError("redaction broke")))
    record = logging.LogRecord("x", logging.WARNING, "f.py", 1, "key %s", (KEYS[0],), None)
    out = utils._RedactingFormatter().format(record)
    assert "withheld" in out and leak_count(out) == 0
    utils._redacting_showwarning(UserWarning(KEYS[0]), UserWarning, "x.py", 1)
    err = capsys.readouterr().err
    assert "withheld" in err and leak_count(err) == 0


def test_e2_showwarning_writes_to_file_else_stderr_and_nothing_if_there_is_none(fake_keys, monkeypatch, capsys):
    buf = StringIO()
    utils._redacting_showwarning(UserWarning("w " + KEYS[0]), UserWarning, "x.py", 7, file=buf, line="y = 2")
    got = buf.getvalue()
    assert got == "x.py:7: UserWarning: w ***\n  y = 2\n"
    assert capsys.readouterr().err == "", "a given file is the only place written"
    utils._redacting_showwarning(UserWarning("w"), UserWarning, "x.py", 7)
    assert "UserWarning: w" in capsys.readouterr().err
    monkeypatch.setattr(sys, "stderr", None)
    utils._redacting_showwarning(UserWarning("w"), UserWarning, "x.py", 7)  # nowhere to write: no raise


def test_e2_showwarning_swallows_write_errors(fake_keys):
    class Closed:
        def write(self, text):
            raise ValueError("I/O operation on closed file")

    utils._redacting_showwarning(UserWarning(KEYS[0]), UserWarning, "x.py", 1, file=Closed())

    class Full:
        def write(self, text):
            raise OSError(28, "no space left")

    utils._redacting_showwarning(UserWarning(KEYS[0]), UserWarning, "x.py", 1, file=Full())


def test_e1_a_handler_whose_write_fails_prints_no_arguments_once_installed(fake_keys, state, capsys):
    """The in-process twin of the subprocess test: handleError's `Arguments: (...)` line is what raiseExceptions=False
    removes (and what the mutation 'raiseExceptions left True' brings back)."""
    class Failing:
        def write(self, text):
            raise OSError(28, "no space left")

        def flush(self):
            pass

    utils.install_redacting_excepthook()
    logger = logging.getLogger("p1-26-failing-write")
    logger.propagate = False
    handler = logging.StreamHandler(Failing())
    logger.addHandler(handler)
    try:
        logger.warning("retrying: %s", KEYS[2])
    finally:
        logger.removeHandler(handler)
    captured = capsys.readouterr()
    n = leak_count(captured.out + captured.err)
    assert "Logging error" not in captured.err and "Arguments" not in captured.err
    assert n == 0, f"{n} 8-character runs of a key on the output"


def test_row8_the_install_twice_leaves_the_same_state(state):
    utils.install_redacting_excepthook()
    first = (sys.excepthook, warnings.showwarning, logging.lastResort.formatter, logging.raiseExceptions)
    utils.install_redacting_excepthook()
    assert (sys.excepthook, warnings.showwarning, logging.lastResort.formatter, logging.raiseExceptions) == first
    assert warnings.showwarning is utils._redacting_showwarning
    assert isinstance(logging.lastResort.formatter, utils._RedactingFormatter)
    assert logging.raiseExceptions is False


def test_e1_no_test_session_has_the_new_hooks_installed_by_a_main():
    """P1-25 E1 again: nothing but a __main__ block installs them, so pytest's own warnings and logging stay."""
    assert warnings.showwarning is not utils._redacting_showwarning
    assert logging.raiseExceptions is True
    assert not isinstance(logging.lastResort.formatter, utils._RedactingFormatter)


# --- row 7 (S2): the unraisable object's repr --------------------------------------------------------------------

def test_row7_the_unraisable_objects_repr_is_redacted_with_redact_working(fake_keys, capsys):
    class Holder:
        def __repr__(self):
            return "<Holder key=" + KEYS[2] + ">"

    try:
        raise RuntimeError("ignored")
    except RuntimeError as e:
        unraisable = type("U", (), {"exc_type": type(e), "exc_value": e, "exc_traceback": e.__traceback__,
                                    "err_msg": "Exception ignored in", "object": Holder()})()
    utils._redacting_unraisablehook(unraisable)
    err = capsys.readouterr().err
    n = leak_count(err)
    assert "Holder" in err and "***" in err and "RuntimeError" in err
    assert n == 0, f"{n} 8-character runs of a key in the unraisable text"


# --- rows 4-6 (E3): no SystemExit with text in the product code ---------------------------------------------------
# A top-level SystemExit("text") is printed by the interpreter itself, never through sys.excepthook: no hook can redact
# it, so product code never raises one. Allowed: no argument, an int literal, None, or a call to main(...). Anything
# else is flagged (a bare name too), unless the line carries `# redact-ok: <reason>` (P1-16's rule).

EXCLUDED = {"scripts/bench_stills.py": "a dev bench: no paid call, no key in any message (D31, P1-25); it is also left "
                                       "out of the entry-point hooks on purpose"}


def _exit_kind(node: ast.AST) -> str | None:
    """What a call or raise exits with that is not allowed: 'sys.exit', 'exit' or 'SystemExit', else None."""
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "exit" and isinstance(func.value, ast.Name) \
                and func.value.id == "sys":
            return "sys.exit"
        if isinstance(func, ast.Name) and func.id in ("exit", "quit"):
            return func.id
        if isinstance(func, ast.Name) and func.id == "SystemExit":
            return "SystemExit"
    return None


def _allowed_argument(arg: ast.AST) -> bool:
    if isinstance(arg, ast.Constant):
        return arg.value is None or (isinstance(arg.value, int) and not isinstance(arg.value, bool))
    if isinstance(arg, ast.UnaryOp) and isinstance(arg.op, (ast.USub, ast.UAdd)):
        return _allowed_argument(arg.operand) and isinstance(arg.operand, ast.Constant)
    return isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name) and arg.func.id == "main"


def exit_hits(source: str) -> list[tuple[int, str]]:
    """(line, what) of each exit with an argument that may be text, not allowed by a `# redact-ok: <reason>`."""
    comments = comments_by_line(source)
    found = []
    for node in ast.walk(ast.parse(source)):
        if _exit_kind(node) is None or all(_allowed_argument(a) for a in node.args) and not node.keywords:
            continue
        lines = range(node.lineno, (node.end_lineno or node.lineno) + 1)
        if not any(_allows(comments.get(n, "")) for n in lines):
            found.append((node.lineno, f"{_exit_kind(node)} with an argument that may be text"))
    return sorted(set(found))


def product_exit_hits() -> list[str]:
    return [f"{path.relative_to(ROOT)}:{line}: {what}"
            for path in product_files() if path.relative_to(ROOT).as_posix() not in EXCLUDED
            for line, what in exit_hits(path.read_text())]


def test_row4_no_product_code_exits_with_text():
    found = product_exit_hits()
    if found:
        pytest.fail("an exit whose argument may be text is printed by the interpreter, unredacted (print(redact(...)) "
                    "to stderr and exit with a number, or `# redact-ok: <reason>`):\n" + "\n".join(found), pytrace=False)


@pytest.mark.parametrize("source", [
    'sys.exit("fatal")', 'sys.exit(f"fatal {x}")', 'raise SystemExit("fatal")', 'raise SystemExit(f"unknown {kinds}")',
    'sys.exit("a %s" % x)', 'sys.exit("a {}".format(x))', "sys.exit(msg)", "sys.exit(str(e))", "sys.exit(*args)",
    'exit("fatal")', "sys.exit(1 if bad else 2)", "sys.exit(True)", 'sys.exit(code="x")', "raise SystemExit(msg)",
    "sys.exit(mainly())", "sys.exit(-x)",
], ids=lambda s: s)
def test_row4_the_rule_flags(source):
    assert exit_hits(source), f"not flagged: {source}"


@pytest.mark.parametrize("source", [
    "sys.exit()", "sys.exit(0)", "sys.exit(1)", "sys.exit(None)", "sys.exit(main())", "sys.exit(main(sys.argv))",
    "raise SystemExit", "raise SystemExit()", "raise SystemExit(2)", "sys.exit(-1)", "exit()",
    "sys.exit(main(argv))",
], ids=lambda s: s)
def test_row5_the_rule_allows(source):
    assert exit_hits(source) == [], f"flagged: {source}"


def test_row5_the_real_entry_points_are_allowed():
    for script in ("qa.py", "scripts/preflight.py", "scripts/make_pilot.py", "pipeline.py"):
        assert exit_hits((ROOT / script).read_text()) == [], script


def test_row4_a_redact_ok_comment_allows_an_exit_only_with_a_reason():
    assert exit_hits('sys.exit(msg)  # redact-ok: msg is a fixed usage line') == []
    for bare in ("# redact-ok:", "# redact-ok", "# redact-ok: short", "# redact-ok: 12345678"):
        assert len(exit_hits(f"sys.exit(msg)  {bare}")) == 1, bare
    wrapped = "raise SystemExit(\n    msg)  # redact-ok: msg is a fixed usage line\n"
    assert exit_hits(wrapped) == []


def test_row4_a_hit_names_its_line():
    assert exit_hits("x = 1\n\nsys.exit('no')\n") == [(3, "sys.exit with an argument that may be text")]


def test_row6_bench_stills_is_excluded_by_name_and_the_exclusion_is_needed():
    """scripts/bench_stills.py:313 raises SystemExit(f"...") with no key in it: excluded, with the reason. The rule does
    see it, so removing the exclusion makes test_row4 fail."""
    source = (ROOT / "scripts/bench_stills.py").read_text()
    hits = exit_hits(source)
    assert [line for line, _ in hits] == [313], hits
    assert set(EXCLUDED) == {"scripts/bench_stills.py"} and all(len(why) > 20 for why in EXCLUDED.values())
    assert "scripts/bench_stills.py" in {p.relative_to(ROOT).as_posix() for p in product_files()}


def test_the_exit_rule_looks_at_the_product_code_it_is_meant_to_police():
    names = {p.relative_to(ROOT).as_posix() for p in product_files()}
    assert {"pipeline.py", "qa.py", "scripts/preflight.py", "scripts/make_pilot.py", "utils.py"} <= names
