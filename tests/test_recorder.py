"""P3-10: with RECORD_LIVE=1 every provider response is saved, redacted, under build/recorded/ (recorder.py).

The real SDKs run (anthropic on httpx2, google-genai on httpx, ElevenLabs on requests) and each fake sits
BELOW them, where the request would leave the process (D30), under a socket guard: the hooks fire exactly as
they would live. Nothing is paid and nothing leaves the machine."""
import base64
import datetime
import hashlib
import itertools
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, quote_plus

import anthropic
import httpx
import httpx2
import pytest
import requests
from google.genai import errors as genai_errors
from netfakes import fake_httpx, fake_httpx2, fake_requests, requests_response
from PIL import Image

import config
import ledger
import recorder
from agents import ai_video, google_client, image_agent, llm, manim_agent, voice
from scripts import preflight

ROOT = Path(__file__).resolve().parents[1]
SECRETS = {"ANTHROPIC_API_KEY": "sk-ant-api03-Qx7Lm2Vb9Tz4Kd8Rw1Ns6Hy",
           "ELEVENLABS_API_KEY": "xi-Jt5Pq3Wc8Zr2Mb7Vf4Ga9Ud",
           "GOOGLE_API_KEY": "AIzaSyHn6Ke1Ys9Xo3Lp8Rt2Cw5Bv7Dq",
           "ELEVENLABS_VOICE_ID": "Vd4Kq9Zm2Xp7Lt5Nw3Hc8Rb"}
ANTHROPIC_KEY, ELEVEN_KEY, GOOGLE_KEY, VOICE_ID = SECRETS.values()
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 3
MP3 = b"ID3\x04\x00\x00" + bytes(range(256)) * 8


def b64(text: str, pad: str = "") -> str:
    return base64.b64encode((pad + text).encode()).decode()


@pytest.fixture
def rec(monkeypatch, no_network, real_anthropic, real_anthropic_models, real_google, real_requests):
    """Recording on, with dummy secrets of 20 or more characters; yields build/recorded."""
    monkeypatch.setattr(config, "RECORD_LIVE", True)
    for name, value in SECRETS.items():
        monkeypatch.setattr(config, name, value)
    monkeypatch.setattr(config, "BUDGET_EUR", 100.0)
    monkeypatch.setattr(config, "RETRY_BASE_S", 0.001)
    monkeypatch.setattr(config, "RETRY_JITTER_S", 0.001)
    monkeypatch.setattr(config, "RETRY_MAX_S", 0.01)
    return Path(config.BUILD_DIR) / "recorded"


def files(rec: Path, provider: str = "") -> list[Path]:
    return sorted((rec / provider if provider else rec).rglob("*.json"))


def saved(rec: Path, provider: str) -> list[dict]:
    return [json.loads(p.read_text()) for p in files(rec, provider)]


def leaks(data: bytes, secret: str) -> list[str]:
    """Which spellings of `secret` are in `data`: plain, URL-encoded, and its base64 at all three alignments in both
    alphabets (the middle of the encoding, which no neighbouring byte can change)."""
    found = [f for f in (secret, quote(secret, safe=""), quote_plus(secret)) if f.encode() in data]
    for pad in (b"", b"p", b"pp"):
        for encode in (base64.b64encode, base64.urlsafe_b64encode):
            middle = encode(pad + secret.encode()).decode().rstrip("=")[4:-4]
            if middle.encode() in data:
                found.append(middle)
    return found


def assert_no_secret_anywhere(rec: Path):
    paths = [p for p in rec.rglob("*") if p.is_file()]
    assert paths, "nothing was recorded"
    for p in paths:
        for name, secret in SECRETS.items():
            assert leaks(p.read_bytes(), secret) == [], f"{name} in {p}"
            assert leaks(str(p.relative_to(rec)).encode(), secret) == [], f"{name} in the file NAME {p.name}"


# --- the fake providers: each echoes the key in every way a provider might --------------------------

def anthropic_provider(request):
    """/v1/messages answers a forced tool call; the key comes back in a header, in a body field in plain text and as
    base64 at three alignments inside long fields (which become stubs). A model GET answers; a bad request echoes the
    key in its error message."""
    headers = {"request-id": ANTHROPIC_KEY, "anthropic-ratelimit-requests-reset": b64(ANTHROPIC_KEY)}
    if request.url.path == "/v1/messages":
        if b"bad" in request.content:
            return httpx2.Response(400, headers=headers, json={"type": "error", "error": {
                "type": "invalid_request_error", "message": f"invalid x-api-key {ANTHROPIC_KEY}"}})
        return httpx2.Response(200, headers=headers, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-x",
            "content": [{"type": "tool_use", "id": "tu_1", "name": "thing", "input": {"ok": True, "note": ANTHROPIC_KEY}}],
            "stop_reason": "tool_use", "stop_sequence": None, "usage": {"input_tokens": 12, "output_tokens": 7},
            "echo": [b64(ANTHROPIC_KEY), b64(ANTHROPIC_KEY, "a"), b64(ANTHROPIC_KEY, "ab")],
            "blobs": [b64(ANTHROPIC_KEY, "p" * n) for n in (600, 601, 602)]})
    return httpx2.Response(200, headers=headers, json={"id": "claude-x", "type": "model", "display_name": "X",
                                                      "created_at": "2026-01-01T00:00:00Z"})


def google_provider(request):
    path = request.url.path
    headers = {"request-id": GOOGLE_KEY, "x-ratelimit-note": b64(GOOGLE_KEY)}
    if b"bad" in request.content:
        return httpx.Response(400, headers=headers, json={"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                                                    "message": f"API key not valid: {GOOGLE_KEY}"}})
    if path.endswith(":generateContent"):
        return httpx.Response(200, headers=headers, json={
            "candidates": [{"content": {"role": "model", "parts": [{"inlineData": {
                "mimeType": "image/png", "data": base64.b64encode(PNG * 4).decode()}}]}, "finishReason": "STOP"}],
            "modelVersion": f"gemini-{GOOGLE_KEY}"})
    return httpx.Response(200, headers=headers, json={"name": path.rsplit("/", 1)[-1], "displayName": "G"})


def eleven_provider(request):
    headers = {"request-id": ELEVEN_KEY, "x-ratelimit-info": b64(ELEVEN_KEY, "a")}
    if b"bad" in (request.body or b""):
        return requests_response(request, 401, json.dumps({"detail": {"status": "invalid_api_key",
                                 "message": f"the key {ELEVEN_KEY} is not valid"}}).encode(),
                                 {**headers, "content-type": "application/json"})
    if "/text-to-speech/" in request.url:
        return requests_response(request, 200, MP3, {**headers, "content-type": "audio/mpeg"})
    return requests_response(request, 200, json.dumps({"tier": "starter", "character_count": 5, "character_limit": 100,
                                                       "voice_id": VOICE_ID}).encode(),
                             {**headers, "content-type": "application/json"})


@pytest.fixture
def providers(rec, monkeypatch):
    fake_httpx2(monkeypatch, anthropic_provider)
    fake_httpx(monkeypatch, google_provider)
    fake_requests(monkeypatch, eleven_provider)
    return rec


def claude(content="hi"):
    return llm.make_client().messages.create(model="claude-x", max_tokens=5,
                                             messages=[{"role": "user", "content": content}])


def eleven(text, tmp_path):
    return voice.narrate(text, tmp_path / "audio")


def gemini(text="hi"):
    client = google_client.make()  # in a variable: a temporary Client closes its own HTTP client (D30)
    return client.models.generate_content(model="m", contents=text)


def gemini_model(name="gemini-x"):
    client = google_client.make()
    return client.models.get(model=name)


# --- scenario 1: no secret in any saved file or file name ------------------------------------------------

def test_no_secret_is_in_any_saved_file_through_all_three_stacks(providers, tmp_path):
    claude()
    with pytest.raises(anthropic.BadRequestError):
        claude("bad")
    llm.make_client().models.retrieve("claude-x")
    gemini()
    with pytest.raises(genai_errors.ClientError):
        gemini("bad")
    gemini_model()
    eleven("A calm line.", tmp_path)
    with pytest.raises(RuntimeError, match="401"):
        eleven("bad line", tmp_path)
    # the key in the URL's query string, on each stack (a plain hooked client / call: the SDKs send keys in headers)
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).get(f"https://generativelanguage.googleapis.com/v1/x?key={GOOGLE_KEY}")
    httpx2.Client(event_hooks=recorder.httpx_hooks("anthropic")).get(f"https://api.anthropic.com/v1/x?api_key={ANTHROPIC_KEY}&alt=json")
    requests.get(f"https://api.elevenlabs.io/v1/x?xi-api-key={ELEVEN_KEY}&token={ELEVEN_KEY}",
                 **recorder.requests_kwargs("elevenlabs"))
    rec = providers
    assert len(files(rec)) == 11
    assert_no_secret_anywhere(rec)
    assert all((rec / p).is_dir() for p in ("anthropic", "google", "elevenlabs"))


def test_the_voice_id_is_in_neither_a_path_nor_a_file_name(providers, tmp_path):
    eleven("A calm line.", tmp_path)
    requests.get(f"https://api.elevenlabs.io/v1/voices/{VOICE_ID}", **recorder.requests_kwargs("elevenlabs"))
    [tts, voice_get] = saved(providers, "elevenlabs")
    assert tts["url"] == "https://api.elevenlabs.io/v1/text-to-speech/<voice_id>?output_format=mp3_44100_128"
    assert voice_get["url"] == "https://api.elevenlabs.io/v1/voices/<voice_id>"
    assert voice_get["response"]["voice_id"] == "<redacted>", "the value scan blanks it in a body"
    assert all(VOICE_ID not in p.name for p in files(providers)) and all("voice-id" in p.name for p in files(providers))


def test_a_url_keeps_only_allowlisted_query_names_values_and_drops_the_rest():
    host = "generativelanguage.googleapis.com"
    url = f"https://{host}:8443/v1/a?key=K1&alt=media&output_format=mp3_44100_128&foo=bar&x"
    assert recorder.redact_url(url, "google") == (f"https://{host}/v1/a?key=<redacted>&alt=media&"
                                                  "output_format=mp3_44100_128&foo=<redacted>&x=<redacted>")
    assert recorder.redact_url(f"https://u:p@{host}/p", "google") == f"https://{host}/p", "no userinfo"


def test_a_host_that_is_not_the_providers_api_keeps_no_path_and_its_file_name_says_so(rec, monkeypatch):
    """A redirect to a signed download URL can carry a token in its path (S4)."""
    assert recorder.redact_url("https://storage.example.com/dl/TOKEN123/clip.mp4?sig=S", "google") == (
        "https://storage.example.com/<redacted>?sig=<redacted>")
    assert recorder.redact_url("https://api.elevenlabs.io/v1/models", "google") == "https://api.elevenlabs.io/<redacted>"
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, json={}))
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).get("https://storage.example.com/dl/TOKEN123/clip.mp4")
    [path] = files(rec)
    assert path.name.endswith("-GET-redacted.json") and "TOKEN123" not in path.name
    assert "TOKEN123" not in path.read_text() and json.loads(path.read_text())["url"] == "https://storage.example.com/<redacted>"


def test_an_unknown_provider_is_refused_by_both_hook_factories():
    for factory in (recorder.httpx_hooks, recorder.requests_kwargs):
        with pytest.raises(ValueError, match="unknown provider"):
            factory("openai")


def test_the_base64_spellings_cover_every_alignment_and_both_alphabets():
    secret = "sk-ant-api03-Qx7Lm2Vb9Tz4Kd8Rw1Ns6Hy"
    forms = recorder._base64_forms(secret)
    for before in (b"", b"a", b"ab", b"abc"):
        for after in (b"", b"x", b"yz"):
            for encode in (base64.b64encode, base64.urlsafe_b64encode):
                text = encode(before + secret.encode() + after).decode()
                assert any(f in text for f in forms), (before, after, text)


def test_a_secret_with_whitespace_is_found_without_it(rec, monkeypatch):
    """google-genai strips the key before it sends it, so a `.env` value with a newline must be scanned stripped too."""
    monkeypatch.setattr(config, "GOOGLE_API_KEY", GOOGLE_KEY + "\n")
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, json={"echo": GOOGLE_KEY, "b": b64(GOOGLE_KEY)}))
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).get("https://generativelanguage.googleapis.com/v1/x")
    assert_no_secret_anywhere(rec)


def test_a_key_with_characters_that_urls_and_json_spell_differently_is_found_in_every_spelling(rec, monkeypatch):
    awkward = 'AIza/Sy+Hn6:Ke1 Ys9=Xo3"Lp8\\q'
    monkeypatch.setattr(config, "GOOGLE_API_KEY", awkward)
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, json={
        "plain": awkward, "quoted": quote(awkward, safe=""), "path_quoted": quote(awkward), "form": quote_plus(awkward),
        "b64": b64(awkward), "text": f"the key {awkward} is wrong"}))
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).get("https://generativelanguage.googleapis.com/v1/x")
    [path] = files(rec)
    assert leaks(path.read_bytes(), awkward) == [] and json.loads(path.read_text())["response"]["plain"] == "<redacted>"
    assert awkward not in path.read_text() and json.dumps(awkward)[1:-1] not in path.read_text()


def test_a_secret_in_the_raw_body_blanks_the_stubs_head_and_nothing_leaks(rec, monkeypatch):
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, content=b"ID3" + GOOGLE_KEY.encode() + b"\0" * 100,
                                                          headers={"content-type": "audio/mpeg"}))
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).get("https://generativelanguage.googleapis.com/v1/x")
    [record] = saved(rec, "google")
    stub = record["response"]["__binary__"]
    assert stub["head_b64"] == "" and stub["head_blanked"] is True and stub["length"] == 3 + len(GOOGLE_KEY) + 100
    assert_no_secret_anywhere(rec)


def test_a_secret_shorter_than_eight_characters_is_not_scanned_for(rec, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_API_KEY", "x")
    monkeypatch.setattr(config, "ELEVENLABS_VOICE_ID", "short12")  # 7: skipped
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "eight888")  # 8: scanned
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, json={"text": "an extra example with short12 and eight888"}))
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).get("https://generativelanguage.googleapis.com/v1/x")
    [record] = saved(rec, "google")
    assert record["response"]["text"] == "an extra example with short12 and <redacted>"


def test_request_headers_are_never_saved_and_only_allowlisted_response_headers_are(rec, monkeypatch):
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, json={}, headers={
        "set-cookie": "session=SECRETCOOKIE", "x-goog-api-key": "echoed", "retry-after": "3", "X-Request-Id": "r1",
        "x-ratelimit-remaining": "9", "anthropic-ratelimit-tokens-limit": "100", "Server": "gfe"}))
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).get(
        "https://generativelanguage.googleapis.com/v1/x", headers={"authorization": "Bearer REQHEADER", "x-api-key": "REQHEADER2"})
    [record] = saved(rec, "google")
    assert record["headers"] == {"content-length": "2", "content-type": "application/json", "retry-after": "3",
                                 "x-request-id": "r1", "x-ratelimit-remaining": "9",
                                 "anthropic-ratelimit-tokens-limit": "100"}
    text = files(rec)[0].read_text()
    assert not any(s in text for s in ("REQHEADER", "SECRETCOOKIE", "authorization", "set-cookie", "gfe"))


# --- scenarios 2 and 3: what a body becomes -----------------------------------------------------------

def test_a_binary_response_is_a_stub_with_hash_length_and_head_and_the_caller_gets_all_the_bytes(providers, tmp_path):
    out = eleven("A calm line.", tmp_path)
    assert out.read_bytes() == MP3, "the hook read the body, and the caller still has all of it"
    [record] = saved(providers, "elevenlabs")
    assert record["response"] == {"__binary__": {"sha256": hashlib.sha256(MP3).hexdigest(), "length": len(MP3),
                                                 "head_b64": base64.b64encode(MP3[:32]).decode(),
                                                 "content_type": "audio/mpeg"}}
    assert record["request"]["model_id"] == config.TTS_MODEL and record["request"]["text"] == "A calm line."
    assert record["status"] == 200 and record["method"] == "POST" and record["provider"] == "elevenlabs"


def test_a_100_kb_base64_field_is_compacted_and_ordinary_long_text_is_kept(rec, monkeypatch):
    raw = os.urandom(75_000)
    data = base64.b64encode(raw).decode()
    assert len(data) == 100_000
    prose = "The stars keep their slow and quiet watch over the dark. " * 40  # long, with spaces
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, json={
        "candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "image/jpeg", "data": data}},
                                              {"text": prose}]}}], "short": "QUJD" * 100}))  # 400 chars: under the cut
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).post("https://generativelanguage.googleapis.com/v1/x",
                                                                  json={"image": data, "prompt": prose})
    [path] = files(rec)
    assert path.stat().st_size < 10_000, "a 100 kB payload (twice) is a few lines"
    record = json.loads(path.read_text())
    parts = record["response"]["candidates"][0]["content"]["parts"]
    assert parts[0]["inlineData"] == {"mimeType": "image/jpeg", "data": {"__binary__": {
        "sha256": hashlib.sha256(raw).hexdigest(), "length": 75_000, "head_b64": base64.b64encode(raw[:32]).decode(),
        "content_type": "image/jpeg", "encoding": "base64"}}}
    assert parts[1]["text"] == prose and record["response"]["short"] == "QUJD" * 100
    assert record["request"]["image"]["__binary__"]["length"] == 75_000 and record["request"]["prompt"] == prose


def test_a_urlsafe_base64_string_is_a_stub_too_and_a_long_run_of_letters_that_is_no_base64_is_stubbed_as_text(rec, monkeypatch):
    raw = bytes(range(256)) * 3
    safe = base64.urlsafe_b64encode(raw).decode()
    odd = "a" * 601  # 601 % 4 == 1: no base64 text has this length
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, json={"safe": safe, "odd": odd}))
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).get("https://generativelanguage.googleapis.com/v1/x")
    [record] = saved(rec, "google")
    assert record["response"]["safe"]["__binary__"]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert record["response"]["odd"]["__binary__"]["encoding"] == "text" and record["response"]["odd"]["__binary__"]["length"] == 601


def test_a_short_redacted_text_body_is_kept_a_long_one_is_a_stub(rec, monkeypatch):
    bodies = {"/short": b"<html>Bad gateway for " + GOOGLE_KEY.encode() + b"</html>", "/long": b"<html>" + b"x " * 2000 + b"</html>"}
    fake_httpx(monkeypatch, lambda request: httpx.Response(502, content=bodies[request.url.path],
                                                          headers={"content-type": "text/html"}))
    client = httpx.Client(event_hooks=recorder.httpx_hooks("google"))
    for path in bodies:
        client.get("https://generativelanguage.googleapis.com" + path)
    short, long_ = saved(rec, "google")
    assert short["response"] == {"__text__": "<html>Bad gateway for <redacted></html>"}
    assert long_["response"]["__binary__"]["length"] == len(bodies["/long"]) and "head_b64" in long_["response"]["__binary__"]


def test_an_empty_body_and_a_request_that_is_not_json_are_null(rec, monkeypatch):
    fake_httpx(monkeypatch, lambda request: httpx.Response(204))
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).post("https://generativelanguage.googleapis.com/v1/x", content=b"not json")
    [record] = saved(rec, "google")
    assert record["request"] is None and record["response"] is None and record["status"] == 204


# --- scenario 4: failure is never fatal ----------------------------------------------------------------

@pytest.fixture
def unwritable(rec):
    """build/recorded is a FILE, so nothing can be saved under it."""
    rec.parent.mkdir(parents=True, exist_ok=True)
    rec.write_text("in the way")
    return rec


LINE = re.compile(r"• recorder: could not save (\w+) response \((\w+)\)\n")


def test_a_hook_that_cannot_write_prints_one_line_and_the_call_still_returns_its_result(
        providers, unwritable, tmp_path, capsys, monkeypatch):
    message = claude()
    assert message.content[0].input["ok"] is True
    parts = gemini().parts
    assert parts[0].inline_data.data == PNG * 4
    out = eleven("A calm line.", tmp_path)
    assert out.read_bytes() == MP3
    printed = LINE.findall(capsys.readouterr().out)
    assert [p for p, _ in printed] == ["anthropic", "google", "elevenlabs"], "one line per response, none more"
    assert unwritable.read_text() == "in the way"


def test_a_hook_that_fails_while_parsing_is_just_as_quiet(providers, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(recorder, "_body", lambda *a, **k: 1 / 0)
    assert claude().content and gemini().parts
    assert LINE.findall(capsys.readouterr().out) == [("anthropic", "ZeroDivisionError"), ("google", "ZeroDivisionError")]


def test_the_failure_line_never_carries_a_key(providers, unwritable, capsys, monkeypatch):
    class KeyedError(Exception):
        pass

    monkeypatch.setattr(recorder, "_save", lambda *a, **k: (_ for _ in ()).throw(KeyedError(GOOGLE_KEY)))
    gemini()
    out = capsys.readouterr().out
    assert out == "• recorder: could not save google response (KeyedError)\n" and GOOGLE_KEY not in out


# --- the hook reads first, outside any try: a read error reaches the SDK's own retry -------------------

class BodyTimesOut(httpx.SyncByteStream):
    def __iter__(self):
        raise httpx.ReadTimeout("slow body")
        yield b""


def google_with_a_slow_first_body(monkeypatch):
    requests_seen = []

    def handler(request):
        requests_seen.append(request.url.path)
        if len(requests_seen) == 1:
            return httpx.Response(200, headers={"content-type": "application/json"}, stream=BodyTimesOut())
        return google_provider(request)

    fake_httpx(monkeypatch, handler)
    return requests_seen


@pytest.mark.parametrize("recording", [False, True])
def test_a_body_that_times_out_mid_read_is_retried_exactly_as_without_recording(rec, monkeypatch, recording):
    monkeypatch.setattr(config, "RECORD_LIVE", recording)
    seen = google_with_a_slow_first_body(monkeypatch)
    parts = gemini().parts
    assert parts[0].inline_data.data == PNG * 4
    assert len(seen) == 2, "the SDK saw the ReadTimeout and retried: 2 requests, then success"
    assert len(files(rec)) == (1 if recording else 0), "the answer that timed out was never saved; the retried one was"


def test_a_slow_body_on_the_anthropic_stack_is_retried_the_same_way(rec, monkeypatch):
    seen = []

    class Slow(httpx2.SyncByteStream):
        def __iter__(self):
            raise httpx2.ReadTimeout("slow body")
            yield b""

    def handler(request):
        seen.append(1)
        return (httpx2.Response(200, stream=Slow()) if len(seen) == 1 else anthropic_provider(request))

    fake_httpx2(monkeypatch, handler)
    monkeypatch.setattr(time, "sleep", lambda s: None)  # the SDK's backoff
    assert claude().content[0].type == "tool_use"
    assert len(seen) == 2 and len(files(rec, "anthropic")) == 1


def test_a_body_that_cannot_be_read_on_the_requests_stack_still_raises_to_the_caller(rec, monkeypatch):
    def broken(request):
        r = requests_response(request, 200)
        r._content = False
        r.raw = type("Raw", (), {"stream": lambda self, *a, **k: (_ for _ in ()).throw(requests.ConnectionError("cut")),
                                 "read": lambda self, *a, **k: (_ for _ in ()).throw(requests.ConnectionError("cut")),
                                 "release_conn": lambda self: None})()
        return r

    fake_requests(monkeypatch, broken)
    with pytest.raises(requests.ConnectionError):
        requests.get("https://api.elevenlabs.io/v1/x", **recorder.requests_kwargs("elevenlabs"))
    assert files(rec) == []


# --- Ctrl-C at each blocking point the recorder adds (the body read, the save) -------------------------------

class CtrlCWhileReading(httpx.SyncByteStream):
    def __iter__(self):
        signal.raise_signal(signal.SIGINT)
        yield b""


def test_a_ctrl_c_while_the_hook_reads_the_body_reaches_the_caller_and_saves_nothing(rec, monkeypatch):
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, stream=CtrlCWhileReading()))
    client = httpx.Client(event_hooks=recorder.httpx_hooks("google"))
    with pytest.raises(KeyboardInterrupt):
        client.get("https://generativelanguage.googleapis.com/v1/x")
    assert files(rec) == []


def test_a_ctrl_c_while_the_google_sdk_reads_a_body_is_not_retried(rec, monkeypatch):
    seen = []
    fake_httpx(monkeypatch, lambda request: seen.append(1) or httpx.Response(200, stream=CtrlCWhileReading()))
    with pytest.raises(KeyboardInterrupt):
        gemini()
    assert seen == [1]


@pytest.mark.parametrize("stack", ["httpx", "requests"])
def test_a_ctrl_c_while_the_hook_saves_is_not_swallowed_as_a_failed_save(providers, tmp_path, monkeypatch, capsys, stack):
    monkeypatch.setattr(recorder, "_body", lambda *a, **k: signal.raise_signal(signal.SIGINT))
    with pytest.raises(KeyboardInterrupt):
        gemini() if stack == "httpx" else eleven("A calm line.", tmp_path)
    assert "could not save" not in capsys.readouterr().out


# --- the same build, again: reruns add files, a second process has names of its own --------------------------

def test_every_call_adds_a_file_and_a_deleted_folder_is_made_again(rec, monkeypatch):
    fake_httpx(monkeypatch, google_provider)
    client = httpx.Client(event_hooks=recorder.httpx_hooks("google"))
    for _ in range(2):
        client.get("https://generativelanguage.googleapis.com/v1/x")
    assert len(files(rec)) == 2, "a rerun adds, it never overwrites"
    shutil.rmtree(rec)
    client.get("https://generativelanguage.googleapis.com/v1/x")
    assert len(files(rec)) == 1


def test_a_second_process_recording_into_the_same_build_in_the_same_second_makes_files_of_its_own(rec, monkeypatch):
    class Frozen(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.datetime(2026, 11, 1, 12, 0, 0, tzinfo=tz)

    monkeypatch.setattr(recorder, "datetime", Frozen)
    fake_httpx(monkeypatch, google_provider)
    client = httpx.Client(event_hooks=recorder.httpx_hooks("google"))
    for pid in (1111, 2222):  # each process counts from 1 again
        monkeypatch.setattr(os, "getpid", lambda pid=pid: pid)
        monkeypatch.setattr(recorder, "_counter", itertools.count(1))
        client.get("https://generativelanguage.googleapis.com/v1/x")
    assert [p.name for p in files(rec)] == [f"20261101T120000-1111-00001-{recorder._TOKEN}-GET-v1-x.json",
                                            f"20261101T120000-2222-00001-{recorder._TOKEN}-GET-v1-x.json"]


# --- the write: never a replace, a temp that is no recording, a name that is free (A1, A2, E2, E6) -----------

def test_a_recording_is_written_without_os_replace_and_leaves_no_temp_file(rec, monkeypatch):
    monkeypatch.setattr(os, "replace", lambda *a, **k: pytest.fail("a recording must never be os.replace()d into place"))
    fake_httpx(monkeypatch, google_provider)
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).get("https://generativelanguage.googleapis.com/v1/x")
    assert [p.name for p in (rec / "google").iterdir()] == [files(rec)[0].name]


def test_the_temp_name_of_a_write_does_not_end_in_json(rec, monkeypatch):
    seen = []
    real_link = os.link
    monkeypatch.setattr(os, "link", lambda src, dst, **kw: seen.append(Path(src).name) or real_link(src, dst, **kw))
    fake_httpx(monkeypatch, google_provider)
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).get("https://generativelanguage.googleapis.com/v1/x")
    [temp] = seen
    assert ".json.partial-" in temp and not temp.endswith(".json") and temp.startswith(files(rec)[0].name)


def test_a_taken_name_gets_the_next_counter_and_five_taken_names_are_one_failure_line(rec, monkeypatch, capsys):
    fake_httpx(monkeypatch, google_provider)
    client = httpx.Client(event_hooks=recorder.httpx_hooks("google"))
    links = []

    def always_taken(src, dst, **kw):
        links.append(Path(dst).name)
        raise FileExistsError(dst)

    monkeypatch.setattr(os, "link", always_taken)
    client.get("https://generativelanguage.googleapis.com/v1/x")
    assert len(links) == recorder.ATTEMPTS == 5 and len({n.split("-")[2] for n in links}) == 5, "a new counter each time"
    assert LINE.findall(capsys.readouterr().out) == [("google", "FileExistsError")]
    assert list(rec.rglob("*")) == [rec / "google"] and files(rec) == [], "nothing saved, no temp file left"


def test_a_disk_without_hard_links_is_one_failure_line_nothing_written_and_no_fallback(rec, monkeypatch, capsys):
    def no_links(src, dst, **kw):
        raise OSError(95, "Operation not supported")

    monkeypatch.setattr(os, "link", no_links)
    monkeypatch.setattr(os, "replace", lambda *a, **k: pytest.fail("no os.replace fallback"))
    fake_httpx(monkeypatch, google_provider)
    assert gemini().parts, "the call goes on"
    assert LINE.findall(capsys.readouterr().out) == [("google", "OSError")]
    assert files(rec) == [] and list((rec / "google").iterdir()) == []


# --- S1 / E5: a secret spread over line breaks is a refusal ---------------------------------------------------

@pytest.mark.parametrize("wrap", ["\n", "\r\n"])
def test_a_secret_in_mime_wrapped_base64_is_not_saved_and_the_call_goes_on(rec, monkeypatch, capsys, wrap):
    encoded = b64(GOOGLE_KEY)
    wrapped = encoded[:9] + wrap + encoded[9:]
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, json={"wrapped": wrapped, "name": "m"}))
    response = httpx.Client(event_hooks=recorder.httpx_hooks("google")).get("https://generativelanguage.googleapis.com/v1/x")
    assert response.json()["name"] == "m"
    assert LINE.findall(capsys.readouterr().out) == [("google", "ValueError")] and files(rec) == []


def test_ordinary_text_with_line_breaks_is_saved(rec, monkeypatch):
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, json={"text": "line one\r\nline two\nline three"}))
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).get("https://generativelanguage.googleapis.com/v1/x")
    assert saved(rec, "google")[0]["response"]["text"] == "line one\r\nline two\nline three"


# --- test gaps the review found (S2) -----------------------------------------------------------------------------

def test_a_secret_that_starts_at_byte_20_of_a_decoded_blob_blanks_the_stubs_head(rec, monkeypatch):
    blob = bytes(range(20)) + GOOGLE_KEY.encode() + os.urandom(600)  # the key is inside the first 32 bytes' reach
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, json={"data": base64.b64encode(blob).decode()}))
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).get("https://generativelanguage.googleapis.com/v1/x")
    [record] = saved(rec, "google")
    stub = record["response"]["data"]["__binary__"]
    assert stub["head_b64"] == "" and stub["head_blanked"] is True and stub["length"] == len(blob)
    assert_no_secret_anywhere(rec)


def test_a_key_in_a_google_path_segment_is_in_neither_the_url_nor_the_file_name(rec, monkeypatch):
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, json={}))
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).get(f"https://generativelanguage.googleapis.com/v1beta/{GOOGLE_KEY}/x")
    [path] = files(rec)
    assert json.loads(path.read_text())["url"] == "https://generativelanguage.googleapis.com/v1beta/<redacted>/x"
    assert path.name.endswith("-GET-v1beta-redacted-x.json")
    assert_no_secret_anywhere(rec)


def test_the_anthropic_client_made_for_recording_is_the_sdks_own_default_client(monkeypatch):
    """`DefaultHttpxClient` keeps the SDK's redirects, timeout and connection limits; a plain httpx client would not."""
    plain = llm.make_client()._client
    monkeypatch.setattr(config, "RECORD_LIVE", True)
    hooked = llm.make_client()._client
    assert isinstance(hooked, anthropic.DefaultHttpxClient) and hooked is not plain
    assert hooked.follow_redirects is True and hooked.timeout == plain.timeout
    for name in ("_max_connections", "_max_keepalive_connections"):
        assert getattr(hooked._transport._pool, name) == getattr(plain._transport._pool, name)
    assert len(hooked.event_hooks["response"]) == 1 and plain.event_hooks["response"] == []


# --- the Veo job: a write failure in the hook, and a redirecting download -----------------------------

SCENE = {"id": 3, "concept": "stars", "narration": "n", "visual_type": "ai_video", "visual_description": "a dark sky"}
OPERATION = {"name": "models/veo/operations/op1", "done": True, "response": {"generateVideoResponse": {
    "generatedSamples": [{"video": {"uri": "https://generativelanguage.googleapis.com/v1beta/files/abc:download?alt=media"}}]}}}


@pytest.fixture
def veo(rec, monkeypatch):
    """The Veo start, poll and download, with a counter of start POSTs; `.redirect` makes the download a 302."""
    ctl = type("Ctl", (), {"starts": 0, "redirect": False, "downloads": 0})()

    def handler(request):
        url = str(request.url)
        if ":predictLongRunning" in url:
            ctl.starts += 1
            return httpx.Response(200, json={"name": "models/veo/operations/op1", "done": False})
        if "/operations/op1" in url:
            return httpx.Response(200, json=OPERATION)
        if url.startswith("https://storage.example.com/"):
            return httpx.Response(200, content=b"mp4bytes", headers={"content-type": "video/mp4"})
        if ":download" in url:
            ctl.downloads += 1
            if ctl.redirect:
                return httpx.Response(302, headers={"location": "https://storage.example.com/blob/1?sig=SIGNED"})
            return httpx.Response(200, content=b"mp4bytes", headers={"content-type": "video/mp4"})
        return httpx.Response(404, json={"error": {"code": 404, "message": "?", "status": "NOT_FOUND"}})

    fake_httpx(monkeypatch, handler)
    monkeypatch.setattr(time, "sleep", lambda s: None)  # the 10 s poll
    ctl.out_dir = Path(config.BUILD_DIR) / "visuals"
    return ctl


def veo_entries():
    return [e for e in ledger.entries() if "seconds" in e["units"]]


def test_a_write_failure_in_the_veo_starts_hook_still_returns_the_operation_and_the_ledger_has_one_entry(
        veo, unwritable, capsys):
    clip = ai_video.render_scene(SCENE, veo.out_dir)
    assert clip.read_bytes() == b"mp4bytes"
    assert veo.starts == 1 and len(veo_entries()) == 1 and veo_entries()[0]["units"] == {"seconds": config.VEO_CLIP_S}
    assert [p for p, _ in LINE.findall(capsys.readouterr().out)] == ["google"] * 3, "start, poll and download, each one line"


def test_a_redirecting_veo_download_works_with_recording_on_and_both_answers_are_saved(veo, rec):
    """`HttpOptions(httpx_client=...)` would replace the SDK's client and lose follow_redirects=True: the download
    would raise APIError 302 after the clip was paid for. `client_args` keeps it."""
    veo.redirect = True
    clip = ai_video.render_scene(SCENE, veo.out_dir)
    assert clip.read_bytes() == b"mp4bytes" and len(veo_entries()) == 1
    records = saved(rec, "google")
    assert [r["status"] for r in records] == [200, 200, 302, 200]
    assert records[2]["response"] is None and records[3]["response"]["__binary__"]["length"] == len(b"mp4bytes")
    assert "SIGNED" not in "".join(p.read_text() for p in files(rec)), "the signed redirect URL is not kept (no location header)"
    assert records[3]["url"] == "https://storage.example.com/<redacted>?sig=<redacted>", "the redirect target keeps no path (S4)"
    assert files(rec)[3].name.endswith("-GET-redacted.json")


def test_the_google_client_keeps_the_sdks_own_httpx_client_when_recording(monkeypatch, real_google):
    monkeypatch.setattr(config, "RECORD_LIVE", True)
    monkeypatch.setattr(config, "GOOGLE_API_KEY", GOOGLE_KEY)
    client = google_client.make()
    options = client._api_client._http_options
    assert options.httpx_client is None and list(options.client_args) == ["event_hooks"]
    inner = client._api_client._httpx_client
    assert inner.follow_redirects is True and inner.event_hooks["response"], "the SDK's own client, hooked"
    assert not inner.is_closed
    client.close()


def test_a_client_the_caller_gives_is_left_alone_even_when_recording(monkeypatch, real_google):
    monkeypatch.setattr(config, "RECORD_LIVE", True)
    monkeypatch.setattr(config, "GOOGLE_API_KEY", GOOGLE_KEY)
    mine = httpx.Client()
    options = google_client.make(httpx_client=mine)._api_client._http_options
    assert options.httpx_client is mine and options.client_args is None and mine.event_hooks["response"] == []
    http = httpx2.Client()
    assert llm.make_client(http_client=http)._client is http and http.event_hooks["response"] == []


# --- scenario 5: recording off ------------------------------------------------------------------------

def test_with_recording_off_nothing_is_written_and_the_client_factories_get_the_base_arguments(
        monkeypatch, tmp_path, no_network, real_anthropic, real_google, real_requests):
    monkeypatch.setattr(config, "RECORD_LIVE", False)
    for name in ("ANTHROPIC_API_KEY", "GOOGLE_API_KEY"):  # dummies: a failing assert would print what it compares
        monkeypatch.setattr(config, name, SECRETS[name])
    seen = {}

    def capture(key):
        return lambda **kw: seen.__setitem__(key, kw)

    monkeypatch.setattr(anthropic, "Anthropic", capture("anthropic"))
    llm.make_client()
    assert seen["anthropic"] == {"api_key": config.ANTHROPIC_API_KEY, "max_retries": config.MAX_RETRIES}
    llm.make_client(max_retries=0, timeout=10)
    assert seen["anthropic"] == {"api_key": config.ANTHROPIC_API_KEY, "max_retries": 0, "timeout": 10}
    import google.genai
    monkeypatch.setattr(google.genai, "Client", capture("google"))
    google_client.make()
    options = seen["google"]["http_options"]
    assert seen["google"]["api_key"] == config.GOOGLE_API_KEY
    assert options.client_args is None and options.httpx_client is None
    assert options.timeout == int(config.GOOGLE_TIMEOUT_S * 1000) and options.retry_options.attempts == config.MAX_RETRIES + 1
    assert recorder.httpx_hooks("google") == {} and recorder.requests_kwargs("elevenlabs") == {}


def test_a_client_built_while_recording_writes_nothing_once_recording_is_off(providers, monkeypatch, tmp_path):
    client, mine = llm.make_client(), google_client.make()
    monkeypatch.setattr(config, "RECORD_LIVE", False)
    client.messages.create(model="claude-x", max_tokens=5, messages=[{"role": "user", "content": "hi"}])
    mine.models.generate_content(model="m", contents="hi")  # `mine` is a variable: the Client stays alive
    assert files(providers) == []


def test_the_elevenlabs_post_gets_exactly_url_headers_json_timeout_when_recording_is_off(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "RECORD_LIVE", False)
    seen = []

    def post(url, headers, json, timeout):  # a fixed signature, like the fakes in tests/test_retries.py
        seen.append(url)
        return type("R", (), {"status_code": 200, "content": b"mp3", "text": "", "headers": {}})()

    monkeypatch.setattr(voice.requests, "post", post)
    voice.narrate("A calm line.", tmp_path)
    assert len(seen) == 1


def test_the_preflight_gets_pass_hooks_only_for_elevenlabs_bodies_never_for_the_host_probe(monkeypatch):
    calls = []
    monkeypatch.setattr(preflight.requests, "get", lambda url, **kw: calls.append((url, kw)) or type(
        "R", (), {"status_code": 200, "headers": {}})())
    monkeypatch.setattr(config, "RECORD_LIVE", False)
    preflight._eleven_get("/v1/models")
    preflight._host("api.elevenlabs.io")
    assert [sorted(kw) for _, kw in calls] == [["headers", "timeout"], ["allow_redirects", "timeout"]]
    calls.clear()
    monkeypatch.setattr(config, "RECORD_LIVE", True)
    preflight._eleven_get("/v1/models")
    preflight._host("api.elevenlabs.io")
    assert sorted(calls[0][1]) == ["headers", "hooks", "timeout"] and sorted(calls[1][1]) == ["allow_redirects", "timeout"]


def test_the_preflights_claude_client_is_the_one_make_client_builds_and_is_hooked_only_when_recording(monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", ANTHROPIC_KEY)
    client = preflight._anthropic_client()
    assert client.max_retries == 0 and client.timeout == config.PREFLIGHT_TIMEOUT_S
    assert client._client.event_hooks["response"] == []
    monkeypatch.setattr(config, "RECORD_LIVE", True)
    client = preflight._anthropic_client()
    assert client.max_retries == 0 and client.timeout == config.PREFLIGHT_TIMEOUT_S and len(client._client.event_hooks["response"]) == 1


def test_a_call_through_the_preflights_client_is_recorded(providers):
    client = preflight._anthropic_client()
    assert client.models.retrieve("claude-x").display_name == "X"
    [record] = saved(providers, "anthropic")
    assert record["method"] == "GET" and record["url"] == "https://api.anthropic.com/v1/models/claude-x"


# --- scenario 6: threads ------------------------------------------------------------------------------

def test_eight_threads_at_once_make_eight_distinct_complete_files(rec, monkeypatch):
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, json={"n": request.url.path, "pad": "word " * 50}))
    client = httpx.Client(event_hooks=recorder.httpx_hooks("google"))
    barrier = threading.Barrier(8)

    def call(i):
        barrier.wait()
        client.get("https://generativelanguage.googleapis.com/v1/same")  # the same path: only the counter tells them apart
        return i

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(call, range(8)))
    paths = files(rec)
    assert len(paths) == 8 == len({p.name for p in paths})
    assert all(json.loads(p.read_text())["status"] == 200 for p in paths)
    assert not list(rec.rglob("*.partial*")), "no half-written file is left"
    assert len({p.name.split("-")[2] for p in paths}) == 8, "the process-wide counter, taken under a lock"


def test_the_file_name_is_a_utc_stamp_pid_counter_method_and_a_slug_of_the_redacted_path(providers, tmp_path):
    claude()
    gemini()
    names = [p.name for p in files(providers)]
    assert re.fullmatch(rf"\d{{8}}T\d{{6}}-{os.getpid()}-\d{{5}}-{recorder._TOKEN}-POST-v1-messages\.json", names[0])
    assert re.fullmatch(rf"\d{{8}}T\d{{6}}-{os.getpid()}-\d{{5}}-{recorder._TOKEN}-POST-v1beta-models-m-generateContent\.json",
                        names[1])
    assert re.fullmatch(r"[0-9a-f]{8}", recorder._TOKEN), "one token per process, no dash"


# --- scenario 7: the SDK still parses after the hook has read the body ----------------------------------

def test_the_sdks_still_parse_the_response_after_the_hook_read_it(providers, monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "_client", llm.make_client())
    result = llm.structured("system", "prompt", "thing", {"type": "object"})
    assert result == {"ok": True, "note": ANTHROPIC_KEY}
    assert ledger.entries()[-1]["units"] == {"input_tokens": 12, "output_tokens": 7}
    out = tmp_path / "still.png"
    image_agent._buy({"id": 1, "visual_description": "a dark sky"}, out)
    assert out.read_bytes() == PNG * 4
    assert len(files(providers, "anthropic")) == 1 and len(files(providers, "google")) == 1


# --- D9 and D11: nothing paid changes ------------------------------------------------------------------

def test_no_paid_cache_key_changes_with_recording_on(monkeypatch, tmp_path):
    scene = {"id": 1, "concept": "c", "narration": "n", "visual_type": "manim", "visual_description": "a dark sky"}
    monkeypatch.setattr(config, "ELEVENLABS_VOICE_ID", VOICE_ID)

    def keys():
        return [voice.cache_path("A calm line.", tmp_path), image_agent.cache_path(scene, tmp_path),
                ai_video.cache_path(scene, tmp_path), manim_agent.cache_path(scene, 5.0, tmp_path),
                image_agent.review_path({**scene, "concept": "c"}, tmp_path)]

    monkeypatch.setattr(config, "RECORD_LIVE", False)
    off = keys()
    monkeypatch.setattr(config, "RECORD_LIVE", True)
    assert keys() == off


def test_recording_adds_no_request_and_no_retry(providers, monkeypatch):
    seen = []
    fake_httpx(monkeypatch, lambda request: seen.append(1) or google_provider(request))
    gemini()
    assert seen == [1] and len(files(providers, "google")) == 1


# --- an exported RECORD_LIVE=1 must not reach make check; and the fixtures contract -------------------------

def test_offline_tests_see_recording_off():
    """Run by the next test with RECORD_LIVE=1 exported."""
    assert config.RECORD_LIVE is False


SUBPROCESS_DUMMIES = {"ANTHROPIC_API_KEY": "dummy-anthropic-key-0123456789ab", "ELEVENLABS_API_KEY": "dummy-eleven-key-0123456789abcd",
                      "GOOGLE_API_KEY": "dummy-google-key-0123456789abcde", "ELEVENLABS_VOICE_ID": "dummy-voice-id-0123456789abcdef"}


def run_pytest(*args, **env):
    """A pytest in a subprocess. During `make check` this process's config holds the REAL keys from .env, and a
    child inherits the environment: all four are overridden with dummies (load_dotenv does not override a
    variable that is set), so nothing a child prints can be a real key."""
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args], cwd=ROOT,
                          capture_output=True, text=True, env={**os.environ, **SUBPROCESS_DUMMIES, **env}, timeout=300)


def test_an_exported_record_live_does_not_change_an_offline_test():
    done = run_pytest("tests/test_recorder.py::test_offline_tests_see_recording_off", RECORD_LIVE="1")
    assert done.returncode == 0 and "1 passed" in done.stdout, done.stdout + done.stderr


# --- W1: the fixture guard never prints a key; S5 and A2: odd fixture folders -----------------------------------

@pytest.mark.parametrize("leak", ["configured", "key shape"])
def test_the_fixture_guard_fails_without_printing_a_key_or_a_configured_secret(tmp_path, leak):
    """Run in a subprocess whose environment carries ALL FOUR keys as dummies (during `make check` this process holds
    the real ones, and a child inherits them), and grep what it printed for each dummy."""
    shape = "sk-ant-api03-DUMMYDUMMYDUMMYDUMMYDUMMY"
    text = SUBPROCESS_DUMMIES["ANTHROPIC_API_KEY"] if leak == "configured" else shape
    folder = tmp_path / "fx" / "anthropic"
    folder.mkdir(parents=True)
    (folder / "20261101T120000-1-00001-abcd1234-POST-v1-messages.json").write_text(json.dumps({
        "provider": "anthropic", "method": "POST", "url": "https://api.anthropic.com/v1/messages", "status": 200,
        "headers": {}, "request": None, "response": {"leaked": text}}))
    done = run_pytest("tests/test_contract.py::test_no_fixture_holds_a_key_or_a_configured_secret",
                      LIVE_FIXTURES_DIR=str(tmp_path / "fx"))
    out = done.stdout + done.stderr
    assert done.returncode == 1 and "holds a key or a configured secret" in out, out
    assert not [v for v in (*SUBPROCESS_DUMMIES.values(), shape) if v in out], "the failure printed a key"


def start_fixture(folder: Path, name="20261101T120000-1-00001-abcd1234-POST-v1beta-models-veo-predictLongRunning.json"):
    (folder / "google").mkdir(parents=True, exist_ok=True)
    (folder / "google" / name).write_text(json.dumps({
        "provider": "google", "method": "POST", "status": "200", "headers": {}, "request": None,
        "url": "https://generativelanguage.googleapis.com/v1beta/models/veo:predictLongRunning"} | {
        "status": 200, "response": {"name": "models/veo/operations/op1"}}))


def test_a_veo_start_with_no_poll_skips_with_a_message_and_a_killed_write_is_ignored(tmp_path):
    start_fixture(tmp_path)
    (tmp_path / "google" / "20261101T120001-1-00002-abcd1234-GET-v1beta-x.json.partial-1-2-abcd1234").write_text("{half")
    done = run_pytest("tests/test_contract.py", "-rs", LIVE_FIXTURES_DIR=str(tmp_path))
    assert done.returncode == 0 and "IndexError" not in done.stdout, done.stdout
    assert re.search(r"SKIPPED .*no poll fixture follows it", done.stdout), done.stdout
    assert "test_every_fixture_is_understood_by_a_parser" not in done.stdout, "the half file is not a fixture (it would fail)"


# --- scenario 8: the contract tests skip with no fixtures and pass with the recorder's own ------------------

def tiny_jpeg() -> bytes:
    import io
    buffer = io.BytesIO()
    image = Image.effect_noise((64, 36), 80).convert("RGB")  # noise: big enough to be a stub, not under 512 characters
    image.save(buffer, "JPEG")
    return buffer.getvalue()


def make_synthetic_fixtures(rec, monkeypatch, tmp_path) -> Path:
    """What a live run would have recorded, made by the recorder from fake providers (one answer per kind the
    contract tests replay), copied into a fixtures folder as the owner would."""
    jpeg = tiny_jpeg()

    def google(request):
        path, url = request.url.path, str(request.url)
        if path.endswith(":generateContent"):
            return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [
                {"text": "here"}, {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(jpeg).decode()}}]},
                "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 5}})
        if ":predictLongRunning" in url:
            return httpx.Response(200, json={"name": "models/veo/operations/op1"})
        if "/operations/op1" in url:
            return httpx.Response(200, json=OPERATION)
        if url.startswith("https://storage.example.com/"):
            return httpx.Response(200, content=b"\0\0\0\x18ftypmp42" + bytes(2000), headers={"content-type": "video/mp4"})
        if ":download" in url:
            return httpx.Response(302, headers={"location": "https://storage.example.com/blob/1?sig=SIGNED"})
        return httpx.Response(200, json={"name": path.rsplit("/", 1)[-1], "displayName": "Display"})

    def eleven_(request):
        path = request.path_url.split("?")[0]
        headers = {"content-type": "application/json"}
        if path.startswith("/v1/text-to-speech/"):
            return requests_response(request, 200, MP3 * 4, {"content-type": "audio/mpeg"})
        if b"nokey" in (request.body or b""):
            return requests_response(request, 401, json.dumps({"detail": {"status": "invalid_api_key", "message": "bad key"}}).encode(), headers)
        bodies = {"/v1/models": [{"model_id": config.TTS_MODEL, "name": "m"}],
                  f"/v1/voices/{VOICE_ID}": {"name": "Calm", "voice_id": VOICE_ID},
                  "/v1/user/subscription": {"tier": "creator", "character_count": 10, "character_limit": 100000}}
        if path in bodies:
            return requests_response(request, 200, json.dumps(bodies[path]).encode(), headers)
        return requests_response(request, 404, json.dumps({"detail": {"status": "voice_not_found", "message": "no"}}).encode(), headers)

    fake_httpx(monkeypatch, google)
    fake_httpx2(monkeypatch, anthropic_provider)
    fake_requests(monkeypatch, eleven_)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    llm.make_client().messages.create(model="claude-x", max_tokens=5, messages=[{"role": "user", "content": "hi"}])
    llm.make_client().models.retrieve("claude-x")
    with pytest.raises(anthropic.BadRequestError):
        claude("bad")
    image_agent._buy({"id": 1, "visual_description": "a dark sky"}, tmp_path / "s.png")
    gemini_model()
    ai_video.render_scene(SCENE, tmp_path / "v")
    eleven("A calm line.", tmp_path)
    for path in ("/v1/models", f"/v1/voices/{VOICE_ID}", "/v1/user/subscription", "/v1/voices/missing"):
        preflight._eleven_get(path)
    requests.get("https://api.elevenlabs.io/v1/models", data=b"nokey", **recorder.requests_kwargs("elevenlabs"))
    target = tmp_path / "fixtures" / "live"
    for p in files(rec):
        (target / p.parent.name).mkdir(parents=True, exist_ok=True)
        (target / p.parent.name / p.name).write_bytes(p.read_bytes())
    assert_no_secret_anywhere(target)
    return target


def test_the_contract_tests_skip_without_fixtures_and_pass_with_the_recorders_own(rec, monkeypatch, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    done = run_pytest("tests/test_contract.py", "-rs", LIVE_FIXTURES_DIR=str(empty))
    assert done.returncode == 0 and re.search(r"^1 passed, \d+ skipped in", done.stdout, re.M), done.stdout  # the one that needs no fixture
    for provider in ("anthropic", "google", "elevenlabs"):
        assert f"{empty}/{provider}" in done.stdout, f"the skip reason names the folder: {provider}"
    fixtures = make_synthetic_fixtures(rec, monkeypatch, tmp_path)
    if os.environ.get("KEEP_FIXTURES"):  # for looking at them by hand
        import shutil
        shutil.copytree(fixtures, os.environ["KEEP_FIXTURES"], dirs_exist_ok=True)
    done = run_pytest("tests/test_contract.py", "-rs", LIVE_FIXTURES_DIR=str(fixtures))
    assert done.returncode == 0 and re.search(r"\d+ passed", done.stdout) and "skipped" not in done.stdout \
        and "failed" not in done.stdout, done.stdout
