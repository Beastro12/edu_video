import functools
import hashlib
import json
import logging
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import traceback
import warnings
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import config


class CommandFailed(RuntimeError):
    """An external command (FFmpeg, Manim) exited with an error."""


def run(cmd: list[str], cwd: str | None = None) -> subprocess.CompletedProcess:
    """Run a command; raise with stderr attached so failures are diagnosable."""
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        raise CommandFailed(
            f"Command failed: {' '.join(cmd)}\n--- stderr (tail) ---\n{redact(result.stderr)[-3000:]}"
        )
    return result


def ebur128_summary(log: str) -> tuple[float, float]:
    """(integrated loudness LUFS, true peak dBTP) from the log of an `ebur128=peak=true` run.
    Silence reads -70.0 LUFS and -inf dBTP."""
    summary = log[log.rfind("Summary:"):]
    integrated = float(re.search(r"I:\s+(-?[\d.]+) LUFS", summary).group(1))
    peak = float(re.search(r"Peak:\s+(-?[\d.]+|-inf) dBFS", summary).group(1))
    return integrated, peak


def duration(path: str | Path) -> float:
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "json", str(path)]).stdout
    return float(json.loads(out)["format"]["duration"])


def video_duration(path: str | Path) -> float:
    """Length of the video stream alone. The container duration also counts the audio,
    which AAC pads to a whole 1024-sample frame."""
    out = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=duration",
               "-of", "json", str(path)]).stdout
    return float(json.loads(out)["streams"][0]["duration"])


def preview_jpeg(path: str | Path, px: int = 1024) -> bytes:
    """A small JPEG of an image (long edge at most `px`), for sending to a vision model."""
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "preview.jpg"
        run(["ffmpeg", "-v", "error", "-y", "-i", str(path),
             "-vf", f"scale='min({px},iw)':'min({px},ih)':force_original_aspect_ratio=decrease",
             "-q:v", "4", "-frames:v", "1", str(out)])
        return out.read_bytes()


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60]


def save_json(path: Path, data) -> None:
    with atomic_output(path) as tmp:  # never a half-written file, even with threads (P1-5)
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False))


_print_lock = threading.Lock()


_KEY_GAP = r"(?:\s|\\[nrt])*"  # P1-25 E7: white space, or a literal backslash-n/r/t (a repr), between a key's characters


@functools.lru_cache(maxsize=32)
def _key_pattern(key: str) -> re.Pattern:
    return re.compile(_KEY_GAP.join(re.escape(c) for c in key))


def redact(text: str) -> str:
    """`text` with any API key in it replaced by ***: for error text that is logged or saved. A key broken by a line
    wrap (white space, or a literal backslash-n in a repr) is found too (P1-25); a key under 8 characters only by
    exact text, so a short test value cannot swallow ordinary words."""
    for key in (config.ANTHROPIC_API_KEY, config.ELEVENLABS_API_KEY, config.GOOGLE_API_KEY):
        if key:
            text = text.replace(key, "***")
            if len(key) >= 8:
                text = _key_pattern(key).sub("***", text)
    return text


def _withheld(exc_type, header: str = "") -> str:
    """What is written when redacting a traceback itself failed: the exception's type name and nothing else (a hook
    that raised would make Python print the original traceback, unredacted)."""
    try:
        name = exc_type.__name__
    except BaseException:
        name = "exception"
    return f"{header}{name} (traceback withheld: redaction failed)\n"


def _write_stderr(text: str) -> None:
    try:
        sys.stderr.write(text)
        sys.stderr.flush()
    except BaseException:
        pass


def _redacting_excepthook(exc_type, exc_value, exc_tb) -> None:
    try:
        text = redact("".join(traceback.format_exception(exc_type, exc_value, exc_tb)))
    except BaseException:
        text = _withheld(exc_type)
    _write_stderr(text)


def _redacting_threading_hook(args) -> None:
    try:
        if args.exc_type is SystemExit:  # as the default: a thread that exits is not an error
            return
        name = args.thread.name if args.thread is not None else threading.get_ident()
        text = redact(f"Exception in thread {name}:\n"
                      + "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))
    except BaseException:
        text = _withheld(getattr(args, "exc_type", None), "Exception in thread: ")
    _write_stderr(text)


def _redacting_unraisablehook(unraisable) -> None:
    try:
        where = unraisable.err_msg or "Exception ignored in"
        obj = f": {unraisable.object!r}" if unraisable.object is not None else ""
        text = redact(f"{where}{obj}\n" + "".join(traceback.format_exception(
            unraisable.exc_type, unraisable.exc_value, unraisable.exc_traceback)))
    except BaseException:
        text = _withheld(getattr(unraisable, "exc_type", None), "Exception ignored: ")
    _write_stderr(text)


def _redacting_showwarning(message, category, filename, lineno, file=None, line=None) -> None:
    """`warnings.showwarning`, redacted (P1-26): written to `file` if one is given, else to stderr, and to nowhere if
    that is None. Never raises: a write error is swallowed, as the default swallows OSError."""
    try:
        text = redact(warnings.formatwarning(message, category, filename, lineno, line))
    except BaseException:
        text = _withheld(category, "warning: ")
    try:
        out = file if file is not None else sys.stderr
        if out is not None:
            out.write(text)
    except Exception:
        pass


class _RedactingFormatter(logging.Formatter):
    """Formats a log record, then redacts it; if formatting fails (a record whose arguments do not fit its message,
    an object whose __str__ raises) it returns a fixed line, never the arguments (P1-26 E1)."""

    def format(self, record: logging.LogRecord) -> str:
        try:
            return redact(super().format(record))
        except BaseException:
            return "log record withheld: formatting or redaction failed"


_LAST_RESORT_FORMATTER = _RedactingFormatter()


def install_redacting_excepthook() -> None:
    """For an entry point's `if __name__ == "__main__":` block, before main() (P1-25 E1; never inside main(), which
    tests run in-process and which would replace pytest's own thread hook): an error nothing caught, in the main
    thread, in another thread, or ignored where it was raised, prints through redact(). The exit status is
    untouched. Also (P1-26): a warning, and a log record that reaches logging's last-resort handler (no handler is
    configured), print through redact(); `logging.raiseExceptions` is turned off because Handler.handleError prints a
    failed record's arguments unredacted. Idempotent."""
    sys.excepthook = _redacting_excepthook
    threading.excepthook = _redacting_threading_hook
    sys.unraisablehook = _redacting_unraisablehook
    warnings.showwarning = _redacting_showwarning
    if logging.lastResort is not None:
        logging.lastResort.setFormatter(_LAST_RESORT_FORMATTER)
    logging.raiseExceptions = False


def log(message: str) -> None:
    """One line, written in one piece: threads' messages don't run into each other. Keys are
    redacted, since messages carry provider error text."""
    with _print_lock:
        sys.stdout.write(redact(message) + "\n")
        sys.stdout.flush()


def load_json(path: Path):
    return json.loads(path.read_text())


# --- Caching -----------------------------------------------------------------
# A cached file is valid only for the exact inputs that produced it. Per-scene files
# are named by that key (so renumbered scenes still find their own files); fixed-name
# outputs such as narrated.mp4 carry the key in a "<name>.key" stamp next to them.

def content_key(*parts) -> str:
    """Short stable hash of JSON-serialisable inputs."""
    blob = json.dumps(parts, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def brief_key(brief: str | None) -> str:
    """Identity of a research brief (P3-1), as stamped in the build folder: "none" without one.
    The pipeline stamps the script with it and metadata checks the kept brief against it, so
    both must hash the same text."""
    return "none" if brief is None else content_key("brief", brief)


def kept_brief(work: Path) -> str | None:
    """The brief kept in a build folder, if it is the one its script was stamped with (P3-1);
    None when there is none, no stamp, or a stamp for another brief. P1-23: also None for either file in an
    odd shape (a folder, a pipe, a link to nothing or a loop, text that is not UTF-8): it never blocks and
    never raises, so a caller that wants to say why looks at the files itself."""
    try:
        text = read_regular_text(work / config.BRIEF_FILE).removeprefix("\ufeff")  # utf-8-sig
        stamp = read_regular_text(work / config.BRIEF_KEY_FILE)
    except (OSError, UnicodeDecodeError):  # NotARegularFile is an OSError
        return None
    return text if stamp.strip() == brief_key(text) else None


class NotARegularFile(OSError):
    """`read_regular_text` found a folder, a FIFO or a device at the path (P1-20)."""


def read_regular_text(path: str | Path) -> str:
    """A regular file's UTF-8 text, read with universal newlines (as `read_text` does), never blocking on a FIFO.
    The file is opened O_NONBLOCK (a FIFO with no writer opens at once; a regular file is unaffected) and its type
    is decided on the DESCRIPTOR with fstat, so a regular file swapped for a FIFO between an earlier `stat` and
    this open (another process) can't hang the caller. NotARegularFile (an OSError) for anything else;
    FileNotFoundError and the rest of OSError, and UnicodeDecodeError, as `read_text` raises them."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_NOCTTY", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise NotARegularFile(f"{path} is not a regular file")
        f = os.fdopen(fd, encoding="utf-8")
    except BaseException:
        os.close(fd)
        raise
    with f:  # owns the descriptor now
        return f.read()


def file_hash(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


@contextmanager
def atomic_output(out: Path) -> Iterator[Path]:
    """Yield a temporary path next to `out` and move it into place only if the block
    succeeds, so a crash never leaves a half-written file that later looks cached."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f"{out.stem}.partial-{os.getpid()}-{threading.get_ident()}{out.suffix}")
    try:
        yield tmp
        os.replace(tmp, out)
    finally:
        tmp.unlink(missing_ok=True)


_output_locks: dict[str, threading.Lock] = {}  # one small lock per output made; kept for the process
_output_locks_guard = threading.Lock()


@contextmanager
def output_lock(out: Path) -> Iterator[None]:
    """One thread at a time makes a given output. Two scenes with the same cache key (a line
    or a picture used twice) then pay once: the second waits and finds the file made."""
    with _output_locks_guard:
        lock = _output_locks.setdefault(str(out), threading.Lock())
    with lock:
        yield


def _stamp(out: Path) -> Path:
    return out.with_name(out.name + ".key")


def is_fresh(out: Path, key: str) -> bool:
    """True if `out` exists and was built from inputs with this key."""
    stamp = _stamp(out)
    return out.exists() and stamp.exists() and stamp.read_text().strip() == key


def remove_output(out: Path) -> None:
    """Delete a fixed-name output and the stamp that vouched for it."""
    _stamp(out).unlink(missing_ok=True)
    out.unlink(missing_ok=True)


@contextmanager
def stamped_output(out: Path, key: str) -> Iterator[Path]:
    """Rebuild a fixed-name output: drop the old stamp first, write atomically,
    then record the new key. A crash at any point leaves no stamp that lies."""
    _stamp(out).unlink(missing_ok=True)
    with atomic_output(out) as tmp:
        yield tmp
    _stamp(out).write_text(key)
