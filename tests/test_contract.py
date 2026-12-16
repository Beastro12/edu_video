"""P3-10: contract tests. Replay the REAL provider answers, recorded by `RECORD_LIVE=1` (recorder.py) and chosen by
hand into tests/fixtures/live/<provider>/*.json, through our real parsing code. Until a live run has made
some, every test here skips, with a reason that names the folder.

How a fixture is matched to a parser: by `method` and the PATH of its `url` (the table KINDS below), never by
file name. The replay sits below the SDKs (D30): the real Anthropic SDK (httpx2), google-genai (httpx) and
`requests` run, and the fake answers where the request would leave the process, under a socket guard.
A fixture's body stubs (`__binary__`) are replayed as synthetic bytes: the recorded head padded with zeros to the
recorded length (at most 1 MB); an image is replaced by a real tiny image of the recorded MIME type, since
`image_agent._buy` runs FFmpeg on anything that is not a PNG.

Make fixtures: README, "Contract fixtures". `LIVE_FIXTURES_DIR` points these tests at another folder (the
recorder's own tests use it to prove the replay works)."""
import base64
import io
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import anthropic
import httpx
import httpx2
import pytest
from google.genai import errors as genai_errors
from netfakes import fake_httpx, fake_httpx2, fake_requests, requests_response
from PIL import Image

import config
import ledger
import recorder
from agents import ai_video, image_agent, llm, voice
from scripts import preflight

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(os.environ.get("LIVE_FIXTURES_DIR") or ROOT / "tests" / "fixtures" / "live")
MAX_PAYLOAD = 1_000_000

# (provider, kind) -> (method, path pattern). Written down here so a recording's shape decides which parser it
# exercises. Google's Veo download is "any other GET": its path is a files/ URI, and a redirect target is on
# another host.
KINDS = {
    ("anthropic", "message"): ("POST", r"/v1/messages"),
    ("anthropic", "model"): ("GET", r"/v1/models/[^/]+"),
    ("google", "image"): ("POST", r"/v1beta/models/[^/:]+:generateContent"),
    ("google", "model"): ("GET", r"/v1beta/models/[^/:]+"),
    ("google", "veo_start"): ("POST", r"/v1beta/models/[^/:]+:predictLongRunning"),
    ("google", "veo_poll"): ("GET", r"/v1beta/.*/operations/[^/]+"),
    ("elevenlabs", "tts"): ("POST", r"/v1/text-to-speech/[^/]+"),
    ("elevenlabs", "models"): ("GET", r"/v1/models"),
    ("elevenlabs", "voice"): ("GET", r"/v1/voices/[^/]+"),
    ("elevenlabs", "subscription"): ("GET", r"/v1/user/subscription"),
}
# The configured secrets, read from config NOW, at import: replay_setup then replaces them with dummies, and
# during `make check` they are the real values from .env. They are never put in an assertion: see the guard below.
CONFIGURED = [v for n in recorder.SECRET_NAMES if len(v := getattr(config, n, None) or "") >= recorder.MIN_SECRET]
KEY_SHAPES = re.compile(r"sk-ant-[A-Za-z0-9_-]{10,}|AIza[A-Za-z0-9_-]{20,}")


def kind_of(record: dict) -> str | None:
    path = urlsplit(record["url"]).path
    for (provider, kind), (method, pattern) in KINDS.items():
        if provider == record["provider"] and method == record["method"] and re.fullmatch(pattern, path):
            return kind
    if record["provider"] == "google" and record["method"] == "GET":
        return "veo_download"
    return None


def order(path: Path):
    """Recording order: UTC stamp, pid, counter."""
    stamp, pid, n = path.name.split("-")[:3]
    return stamp, int(pid), int(n)


def load(provider: str) -> list[tuple[str, dict]]:
    return [(p.name, json.loads(p.read_text())) for p in sorted((FIXTURES / provider).glob("*.json"), key=order)]


def params(provider: str, *kinds: str):
    """One test case per fixture of these kinds; a skip naming the folder if there is none."""
    found = [pytest.param(record, id=name) for name, record in load(provider) if kind_of(record) in kinds]
    return found or [pytest.param(None, id="none", marks=pytest.mark.skip(
        reason=f"no {'/'.join(kinds)} fixture in {FIXTURES / provider} (README: Contract fixtures)"))]


def veo_groups():
    """Each Veo job: the start fixture and the polls and downloads recorded after it, up to the next start."""
    groups, current = [], None
    for name, record in load("google"):
        kind = kind_of(record)
        if kind == "veo_start":
            current = [record]
            groups.append(pytest.param(current, id=name))
        elif current is not None and kind in ("veo_poll", "veo_download"):
            current.append(record)
    return groups or [pytest.param(None, id="none", marks=pytest.mark.skip(
        reason=f"no veo_start fixture in {FIXTURES / 'google'} (a paid Veo run records one; README: Contract fixtures)"))]


# --- replaying a fixture -----------------------------------------------------------------------------

def tiny_image(content_type: str) -> bytes:
    kind = {"image/jpeg": "JPEG", "image/webp": "WEBP"}.get(content_type, "PNG")
    buffer = io.BytesIO()
    Image.new("RGB", (32, 18), "#223344").save(buffer, kind)
    return buffer.getvalue()


def payload(stub: dict) -> bytes:
    """Synthetic bytes for a stub: a real tiny image for an image, else the head padded to the length."""
    content_type = stub.get("content_type") or ""
    if content_type.startswith("image/"):
        return tiny_image(content_type)
    head = base64.b64decode(stub["head_b64"])
    return (head + bytes(MAX_PAYLOAD))[:min(stub["length"], MAX_PAYLOAD)]


def expand(value):
    """A recorded JSON body with each stub put back as a value of the right kind."""
    if isinstance(value, dict):
        if set(value) == {"__binary__"}:
            stub = value["__binary__"]
            return (base64.b64encode(payload(stub)).decode() if stub.get("encoding") == "base64"
                    else "a" * min(stub["length"], MAX_PAYLOAD))
        return {k: expand(v) for k, v in value.items()}
    if isinstance(value, list):
        return [expand(v) for v in value]
    return value


def body_bytes(record: dict) -> bytes:
    response = record["response"]
    if response is None:
        return b""
    if isinstance(response, dict) and set(response) == {"__binary__"}:
        return payload(response["__binary__"])
    if isinstance(response, dict) and set(response) == {"__text__"}:
        return response["__text__"].encode()
    return json.dumps(expand(response)).encode()


def headers_of(record: dict, **extra) -> dict:
    return {**{k: v for k, v in record["headers"].items() if k != "content-length"}, **extra}


def serve_httpx(monkeypatch, pick):
    """google-genai: `pick(request)` gives the fixture (and extra headers) to answer with, or raises."""
    def handler(request):
        record, extra = pick(request)
        return httpx.Response(record["status"], content=body_bytes(record), headers=headers_of(record, **extra))

    fake_httpx(monkeypatch, handler)


def serve_httpx2(monkeypatch, record):
    fake_httpx2(monkeypatch, lambda request: httpx2.Response(
        record["status"], content=body_bytes(record), headers=headers_of(record)))


@pytest.fixture(autouse=True)
def replay_setup(monkeypatch, no_network, tmp_path):
    for name in ("ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "ELEVENLABS_API_KEY"):
        monkeypatch.setattr(config, name, "contract-test-key")
    monkeypatch.setattr(config, "ELEVENLABS_VOICE_ID", "contract-voice")
    monkeypatch.setattr(config, "BUDGET_EUR", 100.0)
    monkeypatch.setattr(config, "MAX_RETRIES", 0)  # one attempt: a recorded 429 or 5xx is the answer to check
    monkeypatch.setattr(time, "sleep", lambda s: None)


# --- the fixtures themselves ---------------------------------------------------------------------------

def all_fixture_files():
    """`*.json` only: a `*.partial-*` file is a write that was killed, never a recording."""
    return [p for p in sorted(FIXTURES.glob("*/*.json"))]


def test_offline_tests_record_nothing():
    """Replaying a fixture must never record one (conftest turns RECORD_LIVE off even if it is exported)."""
    assert config.RECORD_LIVE is False


def test_every_fixture_is_understood_by_a_parser():
    files = all_fixture_files()
    if not files:
        pytest.skip(f"no fixtures in {FIXTURES} (README: Contract fixtures)")
    for path in files:
        record = json.loads(path.read_text())
        assert record["provider"] == path.parent.name, f"{path} is in the wrong provider folder"
        assert kind_of(record) is not None, f"{path}: no parser for {record['method']} {urlsplit(record['url']).path}"
        assert set(record) == {"provider", "method", "url", "status", "headers", "request", "response"}, path


def test_no_fixture_holds_a_key_or_a_configured_secret():
    files = all_fixture_files()
    if not files:
        pytest.skip(f"no fixtures in {FIXTURES} (README: Contract fixtures)")
    # The hits are computed outside any `assert`: pytest prints the operands of a failed assert (a re.Match, a list of
    # hits), and that would print the key. The failure names the file only.
    for path in files:
        text = path.read_text()
        if KEY_SHAPES.search(text) or any(s in text for s in CONFIGURED):
            pytest.fail(f"{path} holds a key or a configured secret", pytrace=False)


# --- Claude --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("record", params("anthropic", "message"))
def test_claude_message_fixture_parses_and_is_ledgered(record, real_anthropic, monkeypatch):
    serve_httpx2(monkeypatch, record)
    client = llm.make_client(max_retries=0)
    messages = [{"role": "user", "content": "hello"}]
    if record["status"] != 200:
        with pytest.raises(anthropic.APIStatusError) as caught:
            llm._create(client=client, max_tokens=5, messages=messages)
        assert caught.value.status_code == record["status"] and isinstance(caught.value.body, dict)
        return
    answer = record["response"]
    resp = llm._create(client=client, max_tokens=5, messages=messages)
    assert resp.stop_reason == answer["stop_reason"] and resp.usage.input_tokens == answer["usage"]["input_tokens"]
    assert ledger.entries()[-1]["units"] == {"input_tokens": answer["usage"]["input_tokens"],
                                             "output_tokens": answer["usage"]["output_tokens"]}
    tools = [b for b in answer["content"] if b["type"] == "tool_use"]
    if tools and answer["stop_reason"] != "max_tokens":
        monkeypatch.setattr(llm, "_client", client)
        assert llm.structured("system", "prompt", tools[0]["name"], {"type": "object"}) == tools[0]["input"]
    texts = [b["text"] for b in answer["content"] if b["type"] == "text"]
    if texts and not tools:
        assert llm.text("system", messages) == "".join(texts)


@pytest.mark.parametrize("record", params("anthropic", "model"))
def test_claude_model_fixture_parses(record, real_anthropic_models, monkeypatch):
    serve_httpx2(monkeypatch, record)
    client = llm.make_client(max_retries=0)
    name = urlsplit(record["url"]).path.rsplit("/", 1)[-1]
    if record["status"] != 200:
        with pytest.raises(anthropic.APIStatusError) as caught:
            client.models.retrieve(name)
        assert caught.value.status_code == record["status"]
        return
    info = client.models.retrieve(name)
    assert info.id == record["response"]["id"] and getattr(info, "display_name", None) == record["response"].get("display_name")


# --- Gemini images -------------------------------------------------------------------------------------

SCENE = {"id": 1, "concept": "c", "narration": "n", "visual_type": "still", "visual_description": "a dark sky"}


@pytest.mark.parametrize("record", params("google", "image"))
def test_gemini_image_fixture_gives_a_png_still(record, real_google, monkeypatch, tmp_path):
    serve_httpx(monkeypatch, lambda request: (record, {}))
    out = tmp_path / "still.png"
    if record["status"] != 200:
        with pytest.raises(genai_errors.APIError) as caught:
            image_agent._buy(SCENE, out)
        assert caught.value.code == record["status"]
        return
    parts = [p for c in record["response"].get("candidates", [])[:1] for p in c.get("content", {}).get("parts", [])]
    images = [p for p in parts if p.get("inlineData", {}).get("data") and not p.get("thought")]
    if not images:
        with pytest.raises(RuntimeError, match="returned no image"):
            image_agent._buy(SCENE, out)
        return
    image_agent._buy(SCENE, out)
    assert out.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and Image.open(out).size == (32, 18)
    assert ledger.entries()[-1]["units"] == {"images": 1}


@pytest.mark.parametrize("record", params("google", "model"))
def test_gemini_model_fixture_is_read_by_the_preflight(record, real_google, monkeypatch, capsys):
    serve_httpx(monkeypatch, lambda request: (record, {}))
    preflight.check_google(preflight.Report())
    lines = capsys.readouterr().out.splitlines()
    assert [ln.split(" ", 1)[0] for ln in lines] == ["PASS" if record["status"] == 200 else "FAIL"] * 2, lines
    if record["status"] != 200:
        assert all(str(record["status"]) in ln for ln in lines), lines


# --- Veo -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("group", veo_groups())
def test_veo_fixtures_replay_start_poll_and_download(group, real_google, monkeypatch, tmp_path):
    start, rest = group[0], group[1:]
    polls = [r for r in rest if kind_of(r) == "veo_poll"]
    downloads = [r for r in rest if kind_of(r) == "veo_download"]
    final = (polls or [start])[-1]["response"] or {}
    if not final.get("done") and not polls and start["status"] == 200:
        pytest.skip("the start fixture says the job is not done and no poll fixture follows it (a paid Veo run records both)")

    def pick(request):
        if request.method == "POST":
            return start, {}
        if "/operations/" in request.url.path:
            return (polls.pop(0) if len(polls) > 1 else polls[0]), {}
        record = downloads.pop(0)
        if 300 <= record["status"] < 400:  # the redirect chain: Location is the next recorded URL
            return record, {"location": downloads[0]["url"] if downloads else "https://redirect.invalid/blob"}
        return record, {}

    serve_httpx(monkeypatch, pick)
    scene = {"id": 3, "concept": "c", "narration": "n", "visual_type": "ai_video", "visual_description": "a dark sky"}
    if start["status"] != 200:
        with pytest.raises(genai_errors.APIError) as caught:
            ai_video.render_scene(scene, tmp_path)
        assert caught.value.code == start["status"]
        return
    samples = (final.get("response") or {}).get("generateVideoResponse", {}).get("generatedSamples")
    if not final.get("done") or final.get("error") or not samples:
        with pytest.raises(RuntimeError):
            ai_video.render_scene(scene, tmp_path)
        return
    if not downloads:
        pytest.skip("the poll fixtures say the job is done but no download fixture follows them")
    last = downloads[-1]
    if last["status"] != 200:
        with pytest.raises(genai_errors.APIError):
            ai_video.render_scene(scene, tmp_path)
        return
    clip = ai_video.render_scene(scene, tmp_path)
    assert clip.read_bytes() == body_bytes(last)
    assert [e["units"] for e in ledger.entries() if "seconds" in e["units"]] == [{"seconds": config.VEO_CLIP_S}]


# --- ElevenLabs ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("record", params("elevenlabs", "tts"))
def test_elevenlabs_tts_fixture_is_parsed_by_voice_buy(record, real_requests, monkeypatch, tmp_path):
    fake_requests(monkeypatch, lambda request: requests_response(
        request, record["status"], body_bytes(record), headers_of(record)))
    out = tmp_path / "line.mp3"
    if record["status"] != 200:
        with pytest.raises(RuntimeError, match=f"ElevenLabs {record['status']}"):
            voice._buy("A calm line.", out, 0.01)
        return
    assert voice._buy("A calm line.", out, 0.01) == out
    assert out.read_bytes() == body_bytes(record)
    assert ledger.entries()[-1]["units"] == {"characters": len("A calm line.")}


CHECK_NAMES = {"models": "elevenlabs models", "voice": "elevenlabs voice", "subscription": "elevenlabs subscription"}


@pytest.mark.parametrize("record", params("elevenlabs", "models", "voice", "subscription"))
def test_elevenlabs_preflight_fixture_is_parsed_by_its_check(record, real_requests, monkeypatch, capsys):
    kind = kind_of(record)
    method, pattern = KINDS[("elevenlabs", kind)]

    def answer(request):
        if re.fullmatch(pattern, urlsplit(request.url).path):
            return requests_response(request, record["status"], body_bytes(record), headers_of(record))
        return requests_response(request, 599, b"{}")  # the other two checks: not this fixture's business

    fake_requests(monkeypatch, answer)
    preflight.check_elevenlabs(preflight.Report())
    lines = {ln.split(": ", 1)[0].split(" ", 1)[1]: ln for ln in capsys.readouterr().out.splitlines()}
    line = lines[CHECK_NAMES[kind]]
    status, _, detail = line.partition(" ")[0], None, line.split(": ", 1)[1]
    body = record["response"]
    if record["status"] == 200 and kind == "subscription":  # the plan named in the answer is the plan reported
        tier = body.get("tier")
        assert status == ("WARN" if not tier or str(tier).lower().startswith("free") else "PASS"), line
        assert not tier or str(tier) in detail, line
    elif record["status"] == 200 and kind == "voice":
        assert status == "PASS" and f"{body.get('name', '?')!r}" in detail, line
    elif record["status"] == 200:  # the models list: our model is listed, or the answer is read and says it is not
        assert status == "PASS" or "is not listed" in detail, line
        assert "unexpected answer" not in detail, line
    else:
        assert status == "FAIL" and (str(record["status"]) in detail or "lacks" in detail or "not found" in detail), line
