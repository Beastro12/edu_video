import ipaddress
import math
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import wave
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import anthropic.resources.messages  # noqa: E402
import anthropic.resources.models  # noqa: E402
import google.genai  # noqa: E402
import requests  # noqa: E402

# Saved before the guard below replaces them, for tests that run the real SDKs against a
# mock HTTP transport (see `real_anthropic`, `real_google`).
_REAL_ANTHROPIC_CREATE = anthropic.resources.messages.Messages.create
_REAL_ANTHROPIC_RETRIEVE = anthropic.resources.models.Models.retrieve
_REAL_GENAI_CLIENT = google.genai.Client
_REAL_REQUESTS = (requests.Session.request, requests.post)
_REAL_SOCKET = SimpleNamespace(connect=socket.socket.connect, connect_ex=socket.socket.connect_ex,
                               sendto=socket.socket.sendto, sendmsg=socket.socket.sendmsg,
                               getaddrinfo=socket.getaddrinfo)


PHOTO_CUE_TYPES = ("still", "ai_video")  # a manim description is a diagram, not a photo


def _cue_problems(scenes, cues, why=""):
    """One message per use of a word from `cues` in a still's or ai_video's description, for
    (chapter number, scene number, scene) triples. Whole words, any case; a space in a phrase also
    matches a hyphen or a line break."""
    cues = sorted(cues, key=len, reverse=True)
    cue = re.compile(r"\b(?:" + "|".join(r"[\s-]+".join(map(re.escape, c.split())) for c in cues) + r")\b",
                     re.IGNORECASE)
    return [f"chapter {number} scene {i}: {m[0]!r} in {'an' if scene['visual_type'][0] in 'aeiou' else 'a'} "
            f"{scene['visual_type']} description{why}"
            for number, i, scene in scenes if scene["visual_type"] in PHOTO_CUE_TYPES
            for m in cue.finditer(scene["visual_description"])]


def photo_cue_problems(scenes):
    """Uses of config.FLAT_PHOTO_CUES (words that pull a picture toward a photograph)."""
    import config

    return _cue_problems(scenes, config.FLAT_PHOTO_CUES)


def medium_cue_problems(scenes):
    """Uses of config.STYLE_MEDIUM_CUES (words naming the medium, which the style suffix supplies)."""
    import config

    return _cue_problems(scenes, config.STYLE_MEDIUM_CUES, ": medium words belong to the style suffix (D25)")


def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True)


def decoded_audio(path) -> tuple[float, list[float]]:
    """The audio as real samples, not as the container claims: (seconds, RMS dBFS per 10 ms).
    A timestamp gap in the stream plays as silence in a player but vanishes here, exactly as it
    does inside FFmpeg filter graphs such as the crossfade chain."""
    with tempfile.TemporaryDirectory() as d:
        wav = Path(d) / "a.wav"
        ff("-i", str(path), "-map", "0:a", "-ac", "1", "-ar", "8000", "-c:a", "pcm_s16le", str(wav))
        with wave.open(str(wav)) as w:
            n, rate = w.getnframes(), w.getframerate()
            samples = struct.unpack(f"<{n}h", w.readframes(n))
    step = rate // 100
    levels = []
    for i in range(0, n, step):
        window = samples[i:i + step]
        rms = math.sqrt(sum(x * x for x in window) / len(window)) / 32768
        levels.append(20 * math.log10(max(rms, 1e-9)))
    return n / rate, levels


def onset_s(levels: list[float], threshold_db: float = -40) -> float:
    """When sound first rises above the threshold (10 ms resolution)."""
    return next(i for i, db in enumerate(levels) if db > threshold_db) / 100


QUIET_NARRATION_READING = """[Parsed_ebur128_1 @ 0x0] Summary:

  Integrated loudness:
    I:         -24.0 LUFS
    Threshold: -34.0 LUFS

  Loudness range:
    LRA:         0.0 LU

  True peak:
    Peak:      -20.0 dBFS
"""


def fake_ffmpeg(cmd, cwd=None, encodes=None):
    """Stands in for assembly.run in tests about a clip's name or arguments, not its pictures or
    sound (P2-6 reads a narration's loudness before it encodes): a loudness reading (`-f null -`)
    is answered with a quiet narration, anything else writes its output file as a stub and is
    appended to `encodes` if given."""
    if cmd[-3:] == ["-f", "null", "-"]:
        return SimpleNamespace(stderr=QUIET_NARRATION_READING)
    if encodes is not None:
        encodes.append(cmd)
    Path(cmd[-1]).write_bytes(b"clip")


_PLAIN_LLM_CLIENT = []


def _plain_llm_client(llm):
    """One un-hooked Anthropic client for the whole session (built while RECORD_LIVE is off)."""
    if not _PLAIN_LLM_CLIENT:
        _PLAIN_LLM_CLIENT.append(llm.make_client())
    return _PLAIN_LLM_CLIENT[0]


class PaidCallInOfflineTest(BaseException):
    """Not an Exception: the pipeline's fallbacks catch Exception, and must not hide this."""


@pytest.fixture(autouse=True)
def offline(request, monkeypatch, tmp_path):
    """Every offline test gets its own build dir, so the spend ledger never touches build/,
    and fails loudly if it reaches a paid API it didn't mock."""
    if any(request.node.get_closest_marker(m) for m in ("live", "live_veo", "live_voice")):
        yield  # the backstop is not installed: a live test is meant to reach the network
        return
    _check_no_leaked_refusals()
    global _CURRENT
    _CURRENT = request.node.nodeid  # never cleared at teardown: a thread refused after it is still blamed on this test
    _install_backstop(monkeypatch)
    import config
    import ledger

    ledger.stopping.clear()  # no test inherits another's stopped run
    ledger.interrupted.clear()
    monkeypatch.setattr(ledger, "_held", 0.0)
    # P1-21: module state a test can set and leave behind (a recording() left out of order, an assembly observer).
    # Setting each to its current value makes pytest put it back at teardown, whatever the test did inside.
    import assembly
    import run_report
    for module, name in ((ledger, "_film"), (ledger, "_run"), (run_report, "_current"), (assembly, "level_observer")):
        monkeypatch.setattr(module, name, getattr(module, name))

    def blocked(*args, **kwargs):
        raise PaidCallInOfflineTest("offline test reached a paid API without mocking it")

    monkeypatch.setattr(config, "BUILD_DIR", str(tmp_path / "build"))
    monkeypatch.setattr(config, "STYLE", "calm")  # VISUAL_STYLE in .env must not change what a test sees
    monkeypatch.setattr(config, "RECORD_LIVE", False)  # an exported RECORD_LIVE=1 must not change `make check` (P3-10)
    llm = sys.modules.get("agents.llm")
    if llm is not None and any(llm._client._client.event_hooks.values()):
        # llm builds its module client at import, so an exported RECORD_LIVE=1 hooked it: the offline run gets a
        # plain one, built as at base. (The other clients, google_client, voice and preflight, are made per call.)
        monkeypatch.setattr(llm, "_client", _plain_llm_client(llm))
    monkeypatch.setattr(requests.Session, "request", blocked)  # requests.post and friends
    monkeypatch.setattr(requests, "post", blocked)
    monkeypatch.setattr(anthropic.resources.messages.Messages, "create", blocked)  # any client
    monkeypatch.setattr(anthropic.resources.models.Models, "retrieve", blocked)
    monkeypatch.setattr(google.genai, "Client", blocked)
    yield
    _check_no_refusals_left(request.node.nodeid)


# --- P1-15: the network backstop ------------------------------------------------------------------------------

class SocketOpened(BaseException):
    """Not an Exception: no retry loop or fallback may swallow it."""


class Refusal(NamedTuple):
    nodeid: str  # the test that was RUNNING when it was refused: not always the test that owns a leaked thread
    kind: str
    target: object
    in_thread: bool  # raised on a thread other than the main one


_REFUSALS = []  # one list for the process (a thread of the code under test appends to it too): Refusal entries
_CURRENT = ""  # the nodeid of the offline test that set up last (reading it and appending a tuple are atomic)
_PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")


def _is_local_name(host):
    """A loopback IP literal or `localhost` (str or bytes). A name that is not an IP and not `localhost` is not
    local: a failed parse is never a pass (E2)."""
    if isinstance(host, (bytes, bytearray)):
        host = bytes(host).decode("ascii", "replace")
    if not isinstance(host, str):
        return False
    if host.lower().rstrip(".") == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    return (getattr(address, "ipv4_mapped", None) or address).is_loopback


def _proxy_ports(environ):
    """The ports of the loopback proxies the environment names (HTTP(S)_PROXY, ALL_PROXY, either case). The
    container's own HTTPS_PROXY is one: a request to any public host would only connect to it (E1)."""
    ports = set()
    for name in _PROXY_VARS:
        value = environ.get(name)
        if not value:
            continue
        parsed = urllib.parse.urlsplit(value if "//" in value else "//" + value)
        try:
            port = parsed.port or {"https": 443, "socks": 1080, "socks4": 1080, "socks4a": 1080,
                                  "socks5": 1080, "socks5h": 1080}.get(parsed.scheme, 80)
        except ValueError:
            continue
        if parsed.hostname and _is_local_name(parsed.hostname):
            ports.add(port)
    return ports


def _pairs(entries):
    return [(r.kind, r.target) for r in entries]


def _check_no_leaked_refusals():
    """E7: a refusal in the record at setup came from a thread an earlier test left running. Fail this test and
    name the test that was running when it was refused (W1); take it out so it does not fail every test after."""
    if _REFUSALS:
        leaked = list(_REFUSALS)
        _REFUSALS.clear()
        who = ", ".join(sorted({r.nodeid for r in leaked}))
        pytest.fail(f"BACKSTOP: a thread of an earlier test ({who}) resolved or connected off-host: {_pairs(leaked)}",
                    pytrace=False)


def _check_no_refusals_left(nodeid):
    """Row 3: a test fails at teardown if the record is not empty, even when the code under test swallowed the
    SocketOpened it was raised. A refusal from a thread other than the main one may come from a thread an earlier
    test left running (the nodeid stored is the test running at that moment), so the message says so (W1)."""
    if _REFUSALS:
        left = list(_REFUSALS)
        _REFUSALS.clear()
        who = f"{nodeid}, or a thread an earlier test left running," if any(r.in_thread for r in left) else nodeid
        pytest.fail(f"BACKSTOP: {who} resolved or connected off-host: {_pairs(left)}", pytrace=False)


def _install_backstop(monkeypatch):
    """P1-15: in an offline test, nothing resolves or sends to a host that is not this machine. Part of `offline`,
    so it is autouse and a live test is exempt. Each refusal is recorded in `_REFUSALS` and raises SocketOpened;
    teardown fails the test while the record is not empty. A test that expects a refusal takes it out with
    `expect_socket_refusals()`, it never switches the guard off.

    - `socket.socket.connect`, `connect_ex`: only a loopback IP literal or `localhost` (and AF_UNIX) pass, never a
      host name that is not `localhost`. The configured proxy's loopback port is refused too (E1): the container
      sets HTTPS_PROXY to a loopback address, a client that goes through it reaches the public net. The proxy
      variables are removed for the test.
    - `socket.socket.sendto`, `sendmsg`: the same for a UDP datagram to an address.
    - `socket.getaddrinfo`: only `localhost`, a loopback literal, None or "" resolve.

    Known limits: subprocesses (pytest children, ffmpeg, manim) are not covered. Nor is anything that happens
    between tests once the patches are undone, or during a live test (the backstop is off). A refusal that a thread
    gets in just before that is recorded and fails the NEXT test at setup (named by the nodeid that was running).
    `_socket.socket` used directly is not patched (the patches are on `socket.socket`). Another loopback listener
    than the environment's proxy is reachable (S2: a /proc snapshot would be Linux-only). Module- and session-scoped
    fixtures run before `offline`; `gethostbyname` and `getfqdn` (no use in the product) are not
    guarded; a `from socket import getaddrinfo` held from before the patch is not either (its connect is still
    refused)."""
    proxy_ports = _proxy_ports(os.environ)
    for name in _PROXY_VARS:
        monkeypatch.delenv(name, raising=False)

    def refuse(kind, target):
        _REFUSALS.append(Refusal(_CURRENT, kind, target, threading.current_thread() is not threading.main_thread()))
        raise SocketOpened(kind, target)

    def check_address(sock, address, kind):
        if sock.family not in (socket.AF_INET, socket.AF_INET6) or not isinstance(address, tuple) or not address:
            return  # AF_UNIX; or no address a real call would take (it raises its own TypeError)
        if not _is_local_name(address[0]):
            refuse(kind, address)
        if len(address) > 1 and address[1] in proxy_ports and kind in ("connect", "connect_ex"):
            refuse(kind, address)

    def connect(self, address):
        check_address(self, address, "connect")
        return _REAL_SOCKET.connect(self, address)

    def connect_ex(self, address):
        check_address(self, address, "connect_ex")
        return _REAL_SOCKET.connect_ex(self, address)

    def sendto(self, data, *rest):
        if rest:
            check_address(self, rest[-1], "sendto")
        return _REAL_SOCKET.sendto(self, data, *rest)

    def sendmsg(self, buffers, *rest, **kwargs):
        address = kwargs.get("address", rest[2] if len(rest) > 2 else None)
        if address is not None:
            check_address(self, address, "sendmsg")
        return _REAL_SOCKET.sendmsg(self, buffers, *rest, **kwargs)

    def getaddrinfo(host, *args, **kwargs):
        if host is not None and host != "" and host != b"" and not _is_local_name(host):
            refuse("getaddrinfo", host)
        return _REAL_SOCKET.getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket.socket, "sendto", sendto)
    monkeypatch.setattr(socket.socket, "sendmsg", sendmsg)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)


@contextmanager
def expect_socket_refusals():
    """For a test about the backstop (or a guard) itself: takes out of the record the refusals raised inside the
    block, and no others, and fails if there was none. Yields the list they are put in when the block ends."""
    start = len(_REFUSALS)
    seen = []
    try:
        yield seen
    finally:
        seen.extend(_pairs(_REFUSALS[start:]))
        del _REFUSALS[start:]
    assert seen, "the block was expected to be refused a connection, and nothing was"


@pytest.fixture
def socket_refusals(offline, request):
    """The backstop's record of refused connects and lookups, for a test that fakes an HTTP stack below its SDK
    (what `no_network`, `ctl.sockets` and `world.sockets` hold). Assert it is empty; the backstop does at teardown."""
    if any(request.node.get_closest_marker(m) for m in ("live", "live_veo", "live_voice")):
        pytest.fail("a live test has no network backstop to read")
    return _REFUSALS


@pytest.fixture
def no_network(socket_refusals):
    """For tests that fake an HTTP stack below its SDK (tests/netfakes.py): a socket opened anywhere, even
    inside code that swallows errors, fails the test (D30). Since P1-15 the guard is the autouse backstop in
    `offline`; this yields its record and asserts it stays empty."""
    yield socket_refusals
    assert socket_refusals == [], "the test opened a network connection"


@pytest.fixture
def stills_approved(monkeypatch):
    """For tests that make stills but aren't about the vision review (P1-2): every still passes."""
    from agents import still_critic
    monkeypatch.setattr(still_critic, "review", lambda scene, still: {"ok": True, "problems": []})


@pytest.fixture
def real_anthropic(monkeypatch):
    """Lift the guard for the Anthropic SDK only. For tests whose client is wired to a mock
    HTTP transport, so nothing leaves the machine."""
    monkeypatch.setattr(anthropic.resources.messages.Messages, "create", _REAL_ANTHROPIC_CREATE)


@pytest.fixture
def real_anthropic_models(monkeypatch):
    """Same, for `client.models.retrieve` (a GET: preflight's model check, and the contract replay)."""
    monkeypatch.setattr(anthropic.resources.models.Models, "retrieve", _REAL_ANTHROPIC_RETRIEVE)


@pytest.fixture
def real_google(monkeypatch):
    """Same, for the Google GenAI SDK only."""
    monkeypatch.setattr(google.genai, "Client", _REAL_GENAI_CLIENT)


@pytest.fixture
def real_requests(monkeypatch):
    """Same, for `requests` (ElevenLabs): the guard on Session.request and requests.post is lifted, so a
    test can fake it below, at `requests.adapters.HTTPAdapter.send`."""
    monkeypatch.setattr(requests.Session, "request", _REAL_REQUESTS[0])
    monkeypatch.setattr(requests, "post", _REAL_REQUESTS[1])


SPEECH_S = [4.0, 5.5, 3.0, 6.0, 4.5, 5.0]  # six scenes: long enough to see ducking past the fades


def build_film(work, media, visuals=None, narrations=None, chapters=None, voices=None, music=True, **overrides):
    """A small film in the pipeline's build-folder layout, made with the real assembly code
    (use with the `small` fixture). Sine tones stand in for the voice, as long as their text
    at WORDS_PER_MIN. `overrides` patch config for the build only (to inject a fault);
    `visuals` swaps a scene's picture; `narrations` / `chapters` set the script.
    `voices` are audio files used as the narrations instead of the tones, one per scene (their
    script text is as long as they are); `music=False` mixes no bed (no music_bed.wav)."""
    import assembly
    import config
    from agents.music import build_bed
    from utils import duration, save_json, video_duration
    saved = {k: getattr(config, k) for k in overrides}
    for k, v in overrides.items():
        setattr(config, k, v)
    try:
        work.mkdir(parents=True, exist_ok=True)
        scenes, manifest, clips = [], [], []
        if voices:
            texts = [" ".join(["calm"] * round(duration(v) * config.WORDS_PER_MIN / 60)) for v in voices]
        else:
            texts = narrations or [" ".join(["calm"] * round(secs * config.WORDS_PER_MIN / 60)) for secs in SPEECH_S]
        for i, text in enumerate(texts, start=1):
            narration = work / f"n{i}.mp3"
            if voices:
                shutil.copyfile(voices[i - 1], narration)
            else:
                secs = round(len(text.split()) * 60 / config.WORDS_PER_MIN, 2)
                ff("-f", "lavfi", "-i", f"sine=f={200 + 30 * i}:d={secs}:sample_rate=44100", str(narration))
            visual, kind = (visuals or {}).get(i, (media / "manim.mp4", "manim"))
            clip = assembly.build_scene_clip(visual, narration, work / "clips", kind, i,
                                             assembly.scene_tail(i - 1, len(texts)))
            scenes.append({"id": i, "chapter": (chapters or [1] * len(texts))[i - 1], "concept": f"c{i}",
                           "narration": text, "visual_type": "manim", "visual_description": "d"})
            manifest.append({"id": i, "concept": f"c{i}", "kind": kind, "audio": narration.name,
                             "visual": str(visual), "clip": str(clip.relative_to(work))})
            clips.append(clip)
        save_json(work / "script.json", {"title": "QA test", "scenes": scenes})
        save_json(work / "manifest.json", {"title": "QA test", "scenes": manifest})
        narrated = assembly.crossfade_concat(clips, work / "narrated.mp4")
        bed = (build_bed([media / "music.wav"], video_duration(narrated), work / "music_bed.wav", "s")
               if music else None)
        return assembly.add_music(narrated, bed, work / "qa-test.mp4")
    finally:
        for k, v in saved.items():
            setattr(config, k, v)


@pytest.fixture
def small(monkeypatch):
    """Low resolution: tests about timing and sound, not pictures."""
    import assembly
    monkeypatch.setattr(assembly, "W", 320)
    monkeypatch.setattr(assembly, "H", 180)


@pytest.fixture(scope="session")
def media(tmp_path_factory):
    """Synthetic stand-ins for paid API outputs: narration, Manim clip, Veo clip, still, music."""
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    d = tmp_path_factory.mktemp("media")
    # 'narration': ElevenLabs returns mono 44.1k mp3; the tone is deliberately quiet so voice levelling is exercised
    ff("-f", "lavfi", "-i", "sine=f=300:d=2:sample_rate=44100", str(d / "n_short.mp3"))
    ff("-f", "lavfi", "-i", "sine=f=350:d=3:sample_rate=44100", str(d / "n_long.mp3"))
    ff("-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=1.5", "-pix_fmt", "yuv420p", str(d / "manim.mp4"))
    # Veo-like: different size/fps and its own audio track, which must be discarded
    ff("-f", "lavfi", "-i", "testsrc=s=1280x720:r=24:d=2", "-f", "lavfi", "-i", "sine=f=1000:d=2",
       "-pix_fmt", "yuv420p", "-shortest", str(d / "ai.mp4"))
    ff("-f", "lavfi", "-i", "testsrc2=s=1024x576", "-frames:v", "1", str(d / "still.png"))
    ff("-f", "lavfi", "-i", "sine=f=220:d=20", "-ac", "2", str(d / "music.wav"))
    return d
