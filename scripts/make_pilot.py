"""The pilot tool (P3-7): make one chapter of a reviewed script into a small film of its own, then
hand what it paid for to the full film.

    python scripts/make_pilot.py make OUT --from topics/NAME --chapters 1 [--topic T] [--film-topic F] [--style S]
    python scripts/make_pilot.py copy PILOT FILM [--from topics/NAME]

`make` writes a seed folder (the chapters chosen, a one-chapter outline, brief.md and its brief.key)
outside topics/ and build/, and prints the pilot's command and the copy command. The pilot then
makes its pictures and narration under build/<pilot>/ like any film.

`copy` puts the pilot's paid audio/ and visuals/ into build/<film>/ so the full film buys only the
rest (D9: every file is named by the hash of what made it; only the folder differs). Nothing is ever
replaced: a file is written under a .partial- name and hard-linked into place, which fails if the
name is taken. It refuses a pilot that has not finished, because the review logs say a picture is
decided, and a log copied without its picture, or before it was done, would stop the film from
making that picture. Nothing is written on a refusal. No paid call is made by either command."""
import argparse
import errno
import fcntl
import json
import os
import re
import secrets
import shutil
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import config  # noqa: E402
import pipeline  # noqa: E402
import run_report  # noqa: E402
from agents import image_agent  # noqa: E402
from utils import (  # noqa: E402
    NotARegularFile,
    brief_key,
    install_redacting_excepthook,
    kept_brief,
    load_json,
    read_regular_text,
    redact,
    slugify,
)

TOPICS = ROOT / "topics"  # the reviewed scripts; module-level so a test can point it elsewhere
PARTIAL = ".partial-"     # the name of a file being made (utils.atomic_output uses it too)
LOG_KINDS = ("still", "ai_video")  # the scenes whose pictures have a review log


class Refusal(Exception):
    """Something the tool will not do; the message says what and what to do about it."""


class SourceGone(Exception):
    """A file to copy vanished, or is no longer a plain file, between listing it and reading it."""


def q(text: str) -> str:
    """A double-quoted shell word: the characters that stay special inside double quotes are escaped."""
    return '"' + re.sub(r'(["\\$`])', r"\\\1", text) + '"'


# --- paths -------------------------------------------------------------------

def inside(path: Path, folder: Path) -> bool:
    """True if `path`, with every symlink followed (a dangling one too), is `folder` or below it."""
    real, base = Path(os.path.realpath(path)), Path(os.path.realpath(folder))
    return real == base or base in real.parents


def is_plain(path: Path) -> bool:
    """A regular file that is not a symlink."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def not_a_folder(path: Path) -> bool:
    """Something is at `path` (a dangling link included) that is not a folder."""
    return os.path.lexists(path) and not path.is_dir()


def list_folder(folder: Path) -> list[Path]:
    """The folder's entries as they are now. The one place the walk lists a folder."""
    try:
        return sorted(folder.iterdir())
    except FileNotFoundError:
        return []


def read_plain(path: Path) -> bytes:
    """The bytes of a plain file, read once, never through a symlink."""
    with open_plain(path) as f:
        return f.read()


def open_plain(path: Path):
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as e:
        raise SourceGone(f"{path.name}: {type(e).__name__}") from e
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise SourceGone(f"{path.name}: no longer a plain file")
    return os.fdopen(fd, "rb")


def put_new(dest: Path, source: Path | None = None, data: bytes | None = None) -> bool:
    """Make `dest` from `source`'s bytes (or `data`) unless the name is taken: a .partial- file is
    written, then hard-linked into place. os.link fails if `dest` exists, so nothing is ever
    replaced, and `dest` never holds half a file. True if made, False if the name was taken."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f"{dest.stem}{PARTIAL}{os.getpid()}-{secrets.token_hex(4)}{dest.suffix}")
    try:
        with open(tmp, "xb") as out:
            if data is not None:
                out.write(data)
            else:
                with open_plain(source) as f:
                    shutil.copyfileobj(f, out)
        try:
            os.link(tmp, dest)
        except FileExistsError:
            return False
        return True
    finally:
        tmp.unlink(missing_ok=True)


def hard_link_problem(folder: Path) -> str | None:
    """Why this disk can't make hard links where `folder` is (or would be), or None. Probes in the
    folder, or its nearest existing parent, with names unique to this run, and removes only those."""
    where = folder
    while not where.is_dir():
        if where.parent == where:
            break
        where = where.parent
    name = f".link-probe-{os.getpid()}-{secrets.token_hex(4)}"
    first, second = where / name, where / f"{name}.link"
    made = []
    try:
        with open(first, "xb"):
            made.append(first)
        os.link(first, second)
        made.append(second)
        return None
    except OSError as e:
        return f"{type(e).__name__}: {e} (probed in {where})"
    finally:
        for path in made:
            path.unlink(missing_ok=True)


def read_text_file(path: Path) -> str | None:
    """A UTF-8 file's text, or None if it is missing, a folder, a pipe, a device, a broken link or not UTF-8.
    utils.read_regular_text opens it without blocking and decides the type on the descriptor, so a FIFO cannot
    hang the tool, not even one swapped in after a check (P1-20 E8, S1). Never pipeline._read_record here: this
    tool's main catches only Refusal, and its callers refuse on None."""
    try:
        return read_regular_text(path)
    except (OSError, UnicodeDecodeError):  # NotARegularFile is an OSError
        return None


def source_label(src: Path) -> str:
    """How a command names the source: topics/<name> when it is one (the commands run from the project
    root), else its full path."""
    src = Path(os.path.abspath(src))
    return f"topics/{src.name}" if src.parent == Path(os.path.abspath(TOPICS)) else str(src)


# --- make --------------------------------------------------------------------

def parse_chapters(text: str) -> list[int]:
    try:
        numbers = [int(part) for part in text.split(",")]
    except ValueError:
        raise Refusal(f"--chapters {text!r}: give chapter numbers like 1 or 1,2") from None
    if not numbers:
        raise Refusal("--chapters: give at least one chapter")
    return sorted(set(numbers))


def check_out(out: Path) -> Path:
    """OUT's resolved path, if the tool may write there."""
    where = Path(os.path.abspath(out))
    if os.path.islink(where) and not where.exists():
        raise Refusal(f"{out} is a dangling link; remove it or pick another folder")
    for name, folder in (("topics/", TOPICS), ("build/", Path(config.BUILD_DIR))):
        if inside(where, folder) or where.is_relative_to(Path(os.path.abspath(folder))):  # through links, or as typed
            raise Refusal(f"{out} is inside {name} ({folder}, or a link into it): a pilot's seed folder belongs "
                          "outside topics/ and build/, so that it is never taken for a topic or a build")
    real = Path(os.path.realpath(where))
    if real.exists():
        if not real.is_dir():
            raise Refusal(f"{out} is a file; pick a folder that doesn't exist or is empty")
        if any(real.iterdir()):
            raise Refusal(f"{out} is not empty; pick another folder, or empty it if an earlier make_pilot.py "
                          "run stopped partway (a folder without brief.key is refused by the pipeline)")
    return real


def make(out_arg: str, src_arg: str, chapters_arg: str, topic: str | None, film_topic: str | None,
         style: str) -> None:
    out = check_out(Path(out_arg))
    chosen = parse_chapters(chapters_arg)
    src = Path(src_arg)
    try:
        brief_bytes = (src / config.BRIEF_FILE).read_bytes()
        brief = brief_bytes.decode("utf-8-sig")
    except (OSError, UnicodeDecodeError) as e:
        raise Refusal(f"{src / config.BRIEF_FILE} cannot be read as UTF-8 text ({type(e).__name__})") from None
    if not brief.strip():
        raise Refusal(f"{src / config.BRIEF_FILE} is empty")
    try:
        files = pipeline._load_seed(src, brief)  # the pipeline's own check, so its refusals are ours
    except ValueError as e:
        raise Refusal(str(e)) from None
    outline = load_json(src / "outline.json")
    listed = [c["number"] for c in outline["chapters"]]
    for n in chosen:
        if n not in listed:
            raise Refusal(f"chapter {n} is not in {src / 'outline.json'} (it lists {', '.join(map(str, listed))})")
        if src / f"chapter_{n:02d}.json" not in files:
            raise Refusal(f"chapter {n} is in the outline but {src / f'chapter_{n:02d}.json'} is missing")

    problem = hard_link_problem(out)
    if problem:
        raise Refusal(f"this disk cannot make hard links ({problem}); make_pilot.py writes every file so that "
                      "nothing is ever replaced, and has no fallback that could")
    out.mkdir(parents=True, exist_ok=True)

    def write(name: str, data: bytes) -> None:
        if not put_new(out / name, data=data):  # never replaces: the name was taken since we looked
            raise Refusal(f"{out / name} appeared while it was being written; nothing of it was replaced. "
                          "Pick another folder or empty this one")

    # The order matters: brief.key goes last, and the pipeline refuses a folder without it, so a stop
    # anywhere leaves a folder that cannot be mistaken for a finished seed.
    for n in chosen:
        name = f"chapter_{n:02d}.json"
        write(name, (src / name).read_bytes())
    kept_outline = {**outline, "chapters": [c for c in outline["chapters"] if c["number"] in chosen]}
    write("outline.json", json.dumps(kept_outline, indent=2, ensure_ascii=False).encode("utf-8"))  # as save_json
    write(config.BRIEF_FILE, brief_bytes)
    kept = (out / config.BRIEF_FILE).read_text(encoding="utf-8-sig")
    write(config.BRIEF_KEY_FILE, brief_key(kept).encode("utf-8"))
    try:
        made = pipeline._load_seed(out, kept)
    except ValueError as e:
        raise Refusal(f"the folder just written does not pass the pipeline's own check: {e}") from None
    if len(made) != len(chosen):
        raise Refusal(f"wrote {len(made)} chapter files in {out}, expected {len(chosen)}")

    pilot_topic = topic or f"pilot {Path(os.path.abspath(src)).name}"
    print(f"Wrote {out}: chapter{'s' if len(chosen) > 1 else ''} {', '.join(map(str, chosen))} of "
          f"{source_label(src)} ({len(made)} chapter file{'s' if len(made) > 1 else ''}, outline.json, "
          f"{config.BRIEF_FILE}, {config.BRIEF_KEY_FILE}).")
    print(f"Run these from {ROOT}.\n")
    print("1. The pilot (the estimate first: add --estimate; it calls nothing):")
    print(f"   python pipeline.py {q(pilot_topic)} --brief {q(str(out / config.BRIEF_FILE))} "
          f"--style {style} --no-ai-video\n")
    print("2. When the pilot has finished, hand its paid audio and pictures to the film:")
    print(f"   python scripts/make_pilot.py copy {q(pilot_topic)} {q(film_topic or '<film topic>')} "
          f"--from {q(source_label(src))}")


# --- copy: the checks ---------------------------------------------------------

def pilot_style(pilot: Path) -> str:
    """The style the pilot's pictures are made in, from its record; refuses if there is none to trust."""
    path = pilot / config.STYLE_FILE
    text = read_text_file(path)
    name = text.strip() if text is not None else None
    if name in config.STYLES:
        return name
    why = ("is missing, a folder, a broken link or not UTF-8 text" if text is None
           else "is empty" if not name else f"says {name!r}, which is not a style ({', '.join(sorted(config.STYLES))})")
    raise Refusal(f"{path} {why}, so the pilot's pictures can't be matched to a style; rerun the pilot once with its "
                  f"--style (it buys nothing already made), or write the style name into {path}")


def read_json(path: Path):
    """A JSON file's content, or None if it is missing or unreadable."""
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None


def current_logs(visuals: Path, scenes, style: str) -> set[str] | None:
    """The names of the review logs the pilot's script reads now, in the pilot's recorded style
    (config.STYLE is part of every log's name); None when script.json can't say, and then every log
    counts. The global is restored whatever happens."""
    if not isinstance(scenes, list):
        return None
    saved = config.STYLE
    try:
        config.STYLE = style
        return {image_agent.review_path(s, visuals).name for s in scenes if s["visual_type"] in LOG_KINDS}
    except (KeyError, TypeError):
        return None
    finally:
        config.STYLE = saved


def parse_log(data: bytes) -> tuple[dict | None, str | None]:
    """(the log, None) if the bytes are a review log that is done, else (None, why not)."""
    try:
        log = json.loads(data)
    except (ValueError, UnicodeDecodeError):
        return None, "it is not readable JSON"
    if not isinstance(log, dict):
        return None, "it is not a JSON object"
    if log.get("done") is not True:
        return None, "it is not finished"
    return log, None


def review_problem(data: bytes, visuals: Path) -> str | None:
    """Why this review log, as read, may not be carried over, or None: it must be a JSON object that is
    done, and the picture it accepted must be a plain file (not a link) in the pilot's visuals."""
    log, why = parse_log(data)
    if log is None:
        return why
    accepted = log.get("accepted")
    if accepted is None:
        return None  # rejected for good: the film falls back to Manim, as the pilot did
    if not isinstance(accepted, str) or not accepted or accepted != Path(accepted).name or accepted in (".", ".."):
        return f"it accepts {accepted!r}, which is not a picture's file name"
    if not is_plain(visuals / accepted):
        return f"its picture {accepted} is missing or not a plain file in the pilot's visuals"
    return None


@dataclass
class Marker:
    """One file of build/<pilot>/running/: a run's marker, and what the kernel says about it. Its content
    (pid, start) is never read: only whether some process still holds its lock decides."""
    name: str
    mtime_ns: int
    state: str  # "going" (a process holds it), "stale" (nobody does: the run was stopped), "unknown" (the disk cannot lock)


def not_plain_marker(path: Path) -> Refusal:
    return Refusal(f"{path} is not a plain file (a folder, link, pipe or socket is in a run marker's place); "
                   "remove it, then copy again")


def read_markers(pilot: Path) -> list[Marker]:
    """The run markers of the pilot, each asked of the kernel, not of its content: a lock taken with
    LOCK_NB says a run holds it (BlockingIOError); a lock we get means the run that wrote it is gone, and is
    let go at once. Only plain `*.json` files count (a .partial- file is a marker still being made). Each is
    lstat-ed first (a folder, link, pipe or socket is refused by name) and opened with O_NOFOLLOW|O_NONBLOCK, so
    nothing here can block or follow a link. A marker that vanishes meanwhile was a run that ended. Reads
    never write and never delete."""
    folder = pilot / config.RUNNING_DIR
    try:
        mode = os.lstat(folder).st_mode
    except FileNotFoundError:
        return []
    except OSError as e:
        raise Refusal(f"{folder} cannot be read ({type(e).__name__}); fix it, then copy again") from None
    if not stat.S_ISDIR(mode):
        raise Refusal(f"{folder} is not a folder; remove it, then copy again")
    try:
        names = sorted(os.listdir(folder))
    except FileNotFoundError:
        return []
    except OSError as e:
        raise Refusal(f"{folder} cannot be read ({type(e).__name__}); fix its permissions, then copy again") from None
    found = []
    for name in names:
        path = folder / name
        if not name.endswith(".json") or PARTIAL in name:
            continue
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            continue  # the run ended between the listing and now
        except OSError as e:
            raise Refusal(f"{path} cannot be read ({type(e).__name__}); fix it, then copy again") from None
        if not stat.S_ISREG(mode):
            raise not_plain_marker(path)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        except FileNotFoundError:
            continue
        except OSError as e:
            raise Refusal(f"{path} cannot be opened ({type(e).__name__}); fix it, then copy again") from None
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise not_plain_marker(path)
            try:
                # shared, not exclusive: two copies looking at one stale marker must not take each other for a run
                # (and a read-only descriptor can take it everywhere); the run holds its lock exclusively
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                found.append(Marker(name, info.st_mtime_ns, "going"))
            except OSError:
                found.append(Marker(name, info.st_mtime_ns, "unknown"))
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
                found.append(Marker(name, info.st_mtime_ns, "stale"))
        finally:
            os.close(fd)
    return found


def report_mtime(pilot: Path) -> int | None:
    try:
        return os.stat(pilot / run_report.FILE).st_mtime_ns
    except OSError:
        return None


def superseded(markers: list[Marker], pilot: Path) -> list[Marker]:
    """The markers of runs that were stopped, when a later run has finished since: run_report.md says
    finished and was written after the marker was. No marker may be going (the caller refuses first). Nothing
    deletes them: they are the evidence that a run was stopped, and the pilot tool does not tidy the build."""
    written = report_mtime(pilot)
    if written is None or run_report.last_outcome(pilot) not in run_report.FINISHED:
        return []
    return [m for m in markers if m.state != "going" and written > m.mtime_ns]


def pilot_state(pilot: Path) -> tuple[frozenset[str], int | None]:
    """(the names of the run markers, when run_report.md was last written): what a run of the pilot changes.
    Taken before the gate and again after the walk; a difference means a run started or ended meanwhile."""
    try:
        names = frozenset(n for n in os.listdir(pilot / config.RUNNING_DIR) if n.endswith(".json"))
    except OSError:
        names = frozenset()
    return names, report_mtime(pilot)


def brief_trouble(pilot: Path) -> str | None:
    """P1-23: why the pilot's brief.md or brief.key can't be read, when either is THERE in a shape that is not a
    readable file; None when each is absent or readable. `kept_brief` says None for both that and "no brief", and
    the refusals that follow must not call a folder "no brief" (they say what to look at instead)."""
    found = []
    for name in (config.BRIEF_FILE, config.BRIEF_KEY_FILE):
        path = pilot / name
        if not os.path.lexists(path):
            continue
        try:
            read_regular_text(path)
        except NotARegularFile:
            found.append(f"{name} is not a file: a folder, a pipe or a device")
        except UnicodeDecodeError:
            found.append(f"{name} is not UTF-8 text")
        except FileNotFoundError:  # there (lexists) but not openable: a link to nothing
            found.append(f"{name} is a link to nothing")
        except OSError as e:
            what = "is a link that loops" if e.errno == errno.ELOOP else f"cannot be read ({type(e).__name__})"
            found.append(f"{name} {what}")
    return "; ".join(found) or None


def rerun_clause(pilot_arg: str, pilot: Path, style: str) -> str:
    """How to run the pilot again without it writing a new script. The pilot's own build holds its script
    and the brief that script was stamped with, so a rerun needs no --brief. A build without them would
    have the pipeline start a script from nothing (an outline call, Claude spend), so then the run
    must be the one `make` printed, which seeds from the pilot's seed folder."""
    if is_plain(pilot / "script.json") and kept_brief(pilot) is not None:
        return f"python pipeline.py {q(pilot_arg)} --style {style} --no-ai-video"
    recorded = read_text_file(pilot / config.SEED_FILE)
    seed = recorded.strip() if recorded and recorded.strip() else "<pilot seed folder>"
    return (f"the pilot command that `make` printed (with --brief {seed}/{config.BRIEF_FILE}): python pipeline.py "
            f"{q(pilot_arg)} --brief {q(seed + '/' + config.BRIEF_FILE)} --style {style} --no-ai-video")


def finished_problem(pilot: Path, pilot_arg: str, style: str, scenes, mine: set[str] | None,
                     markers: list[Marker]) -> str | None:
    """Why the pilot is not finished (the message to refuse with), or None. The pipeline says it, nothing
    is inferred from files a run happens to leave: a run in progress holds the lock of its marker in
    running/ (run_report.mark_running), a run that ended has written run_report.md with its outcome, and a
    script edited since is newer than that report. Then no review log the current script reads may be
    unfinished or unreadable."""
    rerun = rerun_clause(pilot_arg, pilot, style)
    going = [m.name for m in markers if m.state == "going"]
    if going:  # any run going wins over a stopped one
        return (f"the pilot is running (run marker {', '.join(going)} is held); let it finish, then copy")
    left = [m for m in markers if m not in superseded(markers, pilot)]
    cannot = [m.name for m in left if m.state == "unknown"]
    if cannot:
        return (f"this disk cannot lock files, so copy can't tell whether {', '.join(cannot)}'s run is going; "
                f"if none is, delete {pilot / config.RUNNING_DIR / cannot[0]}")
    if left:
        return (f"the pilot's last run did not finish ({pilot / config.RUNNING_DIR / left[0].name} was left by a run that "
                f"was stopped before it could say so); rerun it: {rerun}")
    outcome = run_report.last_outcome(pilot)
    if outcome is None:
        return f"the pilot's last run did not finish (there is no readable {run_report.FILE}); rerun it: {rerun}"
    if outcome not in run_report.FINISHED:
        return f"the pilot's last run did not finish ({outcome}); rerun it: {rerun}"
    try:
        script_ns = os.stat(pilot / "script.json").st_mtime_ns
        report_ns = os.stat(pilot / run_report.FILE).st_mtime_ns
    except OSError:
        return f"the pilot's last run did not finish (script.json is missing); rerun it: {rerun}"
    if report_ns < script_ns:
        return f"the pilot's script changed after its last finished run; rerun it: {rerun}"
    problems = [] if isinstance(scenes, list) else ["script.json is not readable"]
    for path in list_folder(pilot / "visuals"):
        if not (path.name.startswith("review_") and path.name.endswith(".json")) or PARTIAL in path.name:
            continue
        if mine is not None and path.name not in mine:
            continue  # not read by the current script: the film decides that scene itself
        try:
            data = read_plain(path)
        except SourceGone:
            problems.append(f"{path.name} is not a plain file")
            continue
        why = parse_log(data)[1]  # its picture is the per-file check's, at the moment of the copy
        if why:
            problems.append(f"review log {path.name}: {why}")
    if problems:
        return ("the pilot's last run did not finish (" + "; ".join(problems) + f"); rerun it: {rerun}")
    return None


def find_source(src_arg: str | None, pilot: Path) -> Path:
    """The folder of the reviewed script the film is made from: --from, else the one topics/*/brief.md
    that is the pilot's kept brief, by content."""
    if src_arg:
        folder = TOPICS / src_arg if os.sep not in src_arg and (TOPICS / src_arg / config.BRIEF_FILE).exists() \
            else Path(src_arg)
        if not (folder / config.BRIEF_FILE).is_file():
            raise Refusal(f"--from {src_arg}: there is no {config.BRIEF_FILE} in {folder}")
        return folder
    kept = kept_brief(pilot)
    if kept is None:
        trouble = brief_trouble(pilot)
        if trouble:
            raise Refusal(f"the pilot's {config.BRIEF_FILE} or {config.BRIEF_KEY_FILE} can't be read ({trouble}), so "
                          "the film's source can't be found by content: fix it, or say the source with "
                          "--from topics/NAME")
        raise Refusal(f"{pilot} holds no brief the pilot's script was made with, so the film's source can't be "
                      "found by content: say it with --from topics/NAME")
    matches = []
    # lexists, not glob: a link to nothing is a brief.md that can't be read, and must say so (P1-24 E2)
    folders = sorted(d for d in TOPICS.iterdir() if d.is_dir()) if TOPICS.is_dir() else []
    for brief in (d / config.BRIEF_FILE for d in folders if os.path.lexists(d / config.BRIEF_FILE)):
        try:  # opened once, never blocking on a pipe (P1-24); one leading BOM is not part of the brief (utf-8-sig)
            text = read_regular_text(brief).removeprefix("\ufeff")
        except NotARegularFile:
            what = "not a file (a folder or pipe)"
        except UnicodeDecodeError:
            what = "not UTF-8 text"
        except OSError as e:
            what = type(e).__name__
        else:
            what = None
        if what:
            raise Refusal(f"{brief} can't be read ({what}), so it can't be compared with the pilot's brief: "
                          "say the source with --from topics/NAME")
        if text == kept:
            matches.append(brief.parent)
    if len(matches) != 1:
        raise Refusal((f"no brief in {TOPICS}/*/ is the pilot's brief" if not matches else
                       f"{len(matches)} topics hold the pilot's brief ({', '.join(m.name for m in matches)})")
                      + ": say the source with --from topics/NAME")
    return matches[0]


# --- copy: the walk ------------------------------------------------------------

@dataclass
class Walk:
    copied: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    incomplete: list[tuple[str, str, str]] = field(default_factory=list)  # (file, why, what to do)
    rerun: str = ""  # how to run the pilot again, for the fixes that need it


def is_review_log(name: str) -> bool:
    return name.startswith("review_") and name.endswith(".json")


def walk(pilot: Path, film: Path, mine: set[str] | None, result: Walk) -> None:
    for sub in ("audio", "visuals"):
        src = pilot / sub
        if os.path.islink(src):
            result.skipped.append((sub, "a symlinked folder is not followed"))
        elif src.is_dir():
            walk_folder(src, film / sub, sub, pilot / "visuals", mine, result)


def walk_folder(src: Path, dst: Path, rel: str, visuals: Path, mine: set[str] | None, result: Walk) -> None:
    logs = []
    for path in list_folder(src):
        name, shown = path.name, f"{rel}/{path.name}"
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            result.skipped.append((shown, "gone from the pilot after the folder was listed"))
            continue
        if PARTIAL in name:
            result.skipped.append((shown, "a file still being made (.partial-)"))
        elif stat.S_ISLNK(mode):
            result.skipped.append((shown, "a symlink"))
        elif stat.S_ISDIR(mode):
            if shown == "visuals/manim_media":
                result.skipped.append((shown, "Manim's scratch folder, not paid output"))
            elif inside(path, TOPICS):
                result.skipped.append((shown, "a folder inside topics/ is not followed"))
            elif os.path.islink(dst / name) or inside(dst / name, TOPICS):
                result.skipped.append((shown, f"{dst / name} is a link (or inside topics/) in the film: not written through"))
            elif os.path.lexists(dst / name) and not (dst / name).is_dir():
                result.skipped.append((shown, f"{dst / name} is not a folder in the film"))
            else:
                walk_folder(path, dst / name, shown, visuals, mine, result)
        elif not stat.S_ISREG(mode):
            result.skipped.append((shown, "not a regular file"))
        elif rel == "visuals" and is_review_log(name):
            logs.append(path)
        else:
            copy_file(path, dst / name, shown, result)
    for path in logs:  # last in their folder: a log vouches for a picture that must be there first
        copy_log(path, dst / path.name, f"{rel}/{path.name}", visuals, mine, result)


def copy_file(src: Path, dst: Path, shown: str, result: Walk) -> None:
    """Copy one file unless the name is taken, and say which happened."""
    if os.path.lexists(dst):
        result.skipped.append((shown, "already in the film"))
        return
    try:
        made = put_new(dst, source=src)
    except SourceGone as e:
        result.skipped.append((shown, f"gone from the pilot while copying ({e})"))
        return
    if made:
        result.copied.append(shown)
    else:
        result.skipped.append((shown, "already in the film"))


def copy_log(src: Path, dst: Path, shown: str, visuals: Path, mine: set[str] | None, result: Walk) -> None:
    """A review log goes in only with its picture. It is read once, as bytes; those bytes are what is
    judged and what is written, so a log that finishes while we look is either all seen or not at all."""
    if mine is not None and src.name not in mine:
        result.skipped.append((shown, "not read by the pilot's current script: the film decides that scene itself"))
        return
    if os.path.lexists(dst):
        result.skipped.append((shown, "already in the film"))
        return
    try:
        data = read_plain(src)
    except SourceGone as e:
        result.skipped.append((shown, f"gone from the pilot while copying ({e})"))
        return
    why = review_problem(data, visuals)
    fix = f"rerun the pilot (it decides that scene again): {result.rerun}"
    if why and "not finished" in why:
        fix = "the pilot is still working on this scene: let it finish, then copy again"
    if why is None:
        accepted = json.loads(data).get("accepted")
        if accepted is not None:
            picture = dst.parent / accepted
            if not os.path.lexists(picture):  # not made by the walk (it finished after the folder was listed)
                copy_file(visuals / accepted, picture, f"visuals/{accepted}", result)
            if not is_plain(picture):
                why = f"its picture {accepted} is not in the film as a plain file"
                fix = (f"remove {picture}, then copy again" if os.path.lexists(picture)  # a folder or a link
                       else f"rerun the pilot (its picture {accepted} is gone): {result.rerun}")
    if why:
        result.incomplete.append((shown, why, fix))
        return
    if put_new(dst, data=data):
        result.copied.append(shown)
    else:
        result.skipped.append((shown, "already in the film"))


# --- copy ---------------------------------------------------------------------

def copy(pilot_arg: str, film_arg: str, src_arg: str | None) -> int:
    pilot_slug, film_slug = slugify(pilot_arg), slugify(film_arg)
    if not pilot_slug or not film_slug:
        raise Refusal(f"{'PILOT' if not pilot_slug else 'FILM'} gives an empty build name: give the topic the "
                      "pilot (or film) was run with")
    if pilot_slug == film_slug:
        raise Refusal(f"the pilot and the film are the same build ({pilot_slug}): copying a build into itself "
                      "does nothing; give the film's own topic")
    pilot, film = Path(config.BUILD_DIR) / pilot_slug, Path(config.BUILD_DIR) / film_slug
    if not pilot.is_dir():
        raise Refusal(f"there is no pilot build at {pilot}: run the pilot first (python scripts/make_pilot.py make "
                      "prints its command)")

    style = pilot_style(pilot)
    manifest = read_json(pilot / "manifest.json")
    if isinstance(manifest, dict) and isinstance(manifest.get("style"), str) and manifest["style"] != style:
        raise Refusal(f"{pilot / 'manifest.json'} says the pilot was finished in {manifest['style']}, but "
                      f"{pilot / config.STYLE_FILE} says {style}; rerun the pilot once with its --style (it buys nothing "
                      f"already made), or write the style name into {pilot / config.STYLE_FILE}, or finish the pilot "
                      f"in {style} (rerun with --style {style})")

    film_style = film / config.STYLE_FILE
    if os.path.lexists(film_style):
        recorded = read_text_file(film_style)
        recorded = recorded.strip() if recorded is not None else None
        if recorded not in config.STYLES:
            raise Refusal(f"{film_style} is not a style record ({'unreadable' if recorded is None else repr(recorded)}): "
                          "fix it or delete it, then copy again")
        if recorded != style:
            raise Refusal(f"the film is recorded in {recorded} and the pilot in {style}: to make the film in "
                          f"{style}, delete {film_style} (its {recorded} pictures stay on disk) and copy again")
    for folder in (film, film / "audio", film / "visuals"):
        if not_a_folder(folder):
            raise Refusal(f"{folder} is not a folder (a file or a broken link is in its place)")
        if inside(folder, TOPICS):
            raise Refusal(f"{folder} is inside topics/ (or a link into it); a build's files never go there")

    state = pilot_state(pilot)  # before the gate: a run that starts or ends from here on is seen after the walk
    script = read_json(pilot / "script.json")
    scenes = script.get("scenes") if isinstance(script, dict) else None
    mine = current_logs(pilot / "visuals", scenes, style)
    markers = read_markers(pilot)
    problem = finished_problem(pilot, pilot_arg, style, scenes, mine, markers)
    if problem:
        raise Refusal(problem)
    for m in superseded(markers, pilot):
        print(f"note: {pilot / config.RUNNING_DIR / m.name} is superseded (a later run finished); safe to delete")
    source = find_source(src_arg, pilot)
    made_with = kept_brief(pilot)
    trouble = brief_trouble(pilot) if made_with is None else None
    if src_arg and trouble:
        print(f"note: the pilot's {config.BRIEF_FILE} or {config.BRIEF_KEY_FILE} can't be read ({trouble}); "
              f"can't tell whether {source / config.BRIEF_FILE} is the brief the pilot was made with")
    if src_arg and made_with is not None and read_text_file(source / config.BRIEF_FILE) != made_with:
        print(f"note: {source / config.BRIEF_FILE} is not the brief the pilot was made with; the film's script "
              "may differ from the pilot's")
    problem = hard_link_problem(film)
    if problem:
        raise Refusal(f"this disk cannot make hard links ({problem}); copy needs them so that no file is ever "
                      "replaced, and has no fallback that could")

    # Every refusal is behind us. The style record first: a copy that stops later has still said which
    # style these pictures are in. put_new never replaces, so a record that appeared meanwhile wins.
    film.mkdir(parents=True, exist_ok=True)
    if put_new(film_style, data=style.encode("utf-8")):
        print(f"• style: recorded {style} in {film_style}")
    else:
        now = (read_text_file(film_style) or "").strip()
        if now != style:
            raise Refusal(f"{film_style} appeared meanwhile and says {now!r}, not {style}: to make the film in "
                          f"{style}, delete it and copy again (nothing else was written)")
        print(f"• style: {film_style} already says {style}")

    result = Walk(rerun=rerun_clause(pilot_arg, pilot, style))
    walk(pilot, film, mine, result)
    for shown in result.copied:
        print(f"  copied  {shown}")
    for shown, why in result.skipped:
        print(f"  skipped {shown}: {why}")
    print(f"{len(result.copied)} file{'s' if len(result.copied) != 1 else ''} copied, "
          f"{len(result.skipped)} skipped.")
    print("failures.json is not carried over (a pilot failure is asked again).")
    veo = any(p.name.startswith("ai_") and p.suffix == ".mp4" for p in list_folder(pilot / "visuals")) or (
        isinstance(manifest, dict) and any(isinstance(e, dict) and e.get("kind") == "ai"
                                           for e in manifest.get("scenes") or []))
    if veo:
        print("VEO_NOTE: the pilot has Veo clips (ai_*.mp4 / scenes of kind ai). The film command below carries "
              "--no-ai-video, so it will not use them; they stay in the pilot's build and cost nothing more.")
    if pilot_state(pilot) != state:
        print("NOT COMPLETE: the pilot ran while its files were being copied (a run was started, or finished). What "
              "was carried is whole, but what that run makes may not be in the film.\n"
              "  to fix: let the pilot finish, then run the same copy command again; it only adds what is missing.",
              file=sys.stderr)
        for shown, why, fix in result.incomplete:
            print(f"  {shown}: {why}\n    to fix: {fix}", file=sys.stderr)
        return 1
    if result.incomplete:
        print("NOT COMPLETE: these review logs were not carried over, because the picture for each is not "
              "finished or not there (a log copied without its picture would make the film skip that scene):",
              file=sys.stderr)
        for shown, why, fix in result.incomplete:
            print(f"  {shown}: {why}\n    to fix: {fix}", file=sys.stderr)
        print("Then run the same copy command again; it only adds what is missing.", file=sys.stderr)
        return 1
    print("\nNow the film (the estimate first: add --estimate):")
    print(f"   python pipeline.py {q(film_arg)} --brief {q(source_label(source) + '/' + config.BRIEF_FILE)} "
          f"--style {style} --no-ai-video")
    return 0


# --- command line ---------------------------------------------------------------

def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="make_pilot.py", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    m = sub.add_parser("make", help="write a seed folder for a pilot: chosen chapters of a reviewed script")
    m.add_argument("out", metavar="OUT", help="the new folder, outside topics/ and build/; missing or empty")
    m.add_argument("--from", dest="src", required=True, metavar="SRC",
                   help="the reviewed script's folder, e.g. topics/ai-global-workspace")
    m.add_argument("--chapters", required=True, metavar="N[,N]", help="chapter numbers to keep, e.g. 1 or 1,2")
    m.add_argument("--topic", help="the pilot's topic string (its build folder's name); default: pilot <SRC's name>")
    m.add_argument("--film-topic", help="the full film's topic string, for the copy command")
    m.add_argument("--style", choices=sorted(config.STYLES), default="flat", help="the pilot's style (default: flat)")
    c = sub.add_parser("copy", help="give the film the pilot's paid audio/ and visuals/ (never replaces a file)")
    c.add_argument("pilot", metavar="PILOT", help="the pilot's topic string, as run")
    c.add_argument("film", metavar="FILM", help="the full film's topic string, as it will be run")
    c.add_argument("--from", dest="src", metavar="SRC",
                   help="the reviewed script's folder (default: the topics/ folder whose brief.md is the pilot's)")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "make":
            make(args.out, args.src, args.chapters, args.topic, args.film_topic, args.style)
            return 0
        return copy(args.pilot, args.film, args.src)
    except Refusal as e:
        print(f"make_pilot.py: {redact(str(e))}", file=sys.stderr)  # P1-25 E5: through redact, like every other message
        return 2
    except KeyboardInterrupt:
        print("make_pilot.py: interrupted; no file is half-written; run the same command again to finish",
              file=sys.stderr)
        return 130
    except OSError as e:
        print(f"make_pilot.py: stopped by {type(e).__name__}: {redact(str(e))}. Every file already made is whole; fix "
              "this and run the same command again", file=sys.stderr)
        return 1


if __name__ == "__main__":
    install_redacting_excepthook()  # P1-25: an uncaught error prints through redact(); here, never inside main() (E1)
    sys.exit(main())
