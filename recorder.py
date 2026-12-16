"""Record what the providers really answer, redacted, as contract fixtures (P3-10).

Off unless `RECORD_LIVE=1`. Then every response of the three HTTP stacks is saved as one JSON file under
`build/recorded/<provider>/`, and `tests/test_contract.py` can replay chosen files through the real
parsing code. The offline tests' fakes are our reading of each provider's docs; these are the real shapes.

Where it hooks, one place per stack and nothing else changes:
- Anthropic: `llm.make_client` gives the SDK an httpx client with `httpx_hooks("anthropic")`.
- Google: `google_client.make` passes the hooks in `HttpOptions.client_args` (never `httpx_client`: that
  replaces the SDK's own client, which loses `follow_redirects` and `close()`, D33).
- ElevenLabs: `requests.post(..., **requests_kwargs("elevenlabs"))`.

Redaction, two layers, secrets read from `config` at write time (never printed or logged):
1. Structural: no request header is saved; only an allowlist of response headers; a URL keeps only the query
   names in QUERY_ALLOWED (every other value becomes `<redacted>`), and an ElevenLabs path's voice id becomes
   `<voice_id>`; a body that is binary, or a string that is a long run of base64, is stored as a stub (hash,
   length, first 32 bytes).
2. Value scan: the serialised record has every configured secret replaced by `<redacted>`: in plain, JSON,
   URL-encoded and base64 (standard and urlsafe, at all three alignments) form, also with the whitespace the
   SDKs strip. A secret under MIN_SECRET characters is not scanned for, so a test dummy such as "x" cannot
   blank ordinary text.

A failure here is never fatal: the hook reads the body first and outside any `try`, so a read error reaches
the SDK's retry unchanged; everything after (parsing, redacting, writing) is inside `except Exception` and
costs one printed line. The recorder adds no request, no retry and no paid call."""
import base64
import hashlib
import itertools
import json
import math
import os
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, quote_plus, urlsplit

import config
from utils import log

PROVIDER_HOSTS = {"anthropic": "api.anthropic.com", "google": "generativelanguage.googleapis.com",
                  "elevenlabs": "api.elevenlabs.io"}   # a response from any other host (a redirect to a signed download) keeps no path
ATTEMPTS = 5                   # names tried for one recording before the save is given up
MIN_SECRET = 8                 # a configured secret shorter than this is not scanned for
MIN_FORM = 6                   # nor is a derived (base64) form shorter than this
STUB_MIN_CHARS = 512           # a JSON string this long and entirely base64 alphabet is stored as a stub
HEAD_BYTES = 32
TEXT_BODY_MAX = 2048           # a redacted non-JSON text body up to this long is kept as text
REDACTED = "<redacted>"
QUERY_ALLOWED = ("alt", "output_format")
HEADERS_ALLOWED = ("content-type", "content-length", "request-id", "x-request-id", "retry-after")
SECRET_NAMES = ("ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY", "GOOGLE_API_KEY", "ELEVENLABS_VOICE_ID")
_BASE64 = re.compile(r"[A-Za-z0-9+/_-]+={0,2}")
_VOICE_PATH = re.compile(r"(/(?:text-to-speech|voices)/)[^/?#]+")

_counter = itertools.count(1)   # process-wide: in_parallel threads record at once
_counter_lock = threading.Lock()
_TOKEN = secrets.token_hex(4)   # one per process: a restart under the same pid in the same second names its files differently


# --- Where it hooks -----------------------------------------------------------------------------

def httpx_hooks(provider: str) -> dict:
    """httpx `event_hooks` for `provider` (works for httpx and httpx2): {"response": [hook]}, or {} when
    recording is off, so a client built then is built exactly as without the recorder."""
    if provider not in PROVIDER_HOSTS:
        raise ValueError(f"unknown provider {provider!r}")
    if not config.RECORD_LIVE:
        return {}

    def hook(response, **kwargs):
        response.read()  # first, outside any try: a read error (a timeout) must reach the SDK's retry unchanged
        if not config.RECORD_LIVE:
            return None
        try:
            request = response.request
            try:
                request_body = request.content
            except Exception:  # a streamed request body was never read
                request_body = None
            _save(provider, request.method, str(request.url), response.status_code, response.headers,
                  request_body, response.content)
        except Exception as e:
            _failed(provider, e)
        return None

    return {"response": [hook]}


def requests_kwargs(provider: str) -> dict:
    """Extra keyword arguments for a `requests` call: {"hooks": {"response": [hook]}}, or {} when recording
    is off, so the call gets exactly the arguments it has without the recorder."""
    if provider not in PROVIDER_HOSTS:
        raise ValueError(f"unknown provider {provider!r}")
    if not config.RECORD_LIVE:
        return {}

    def hook(r, *args, **kwargs):
        content = r.content  # first, outside any try (see httpx_hooks)
        if not config.RECORD_LIVE:
            return None
        try:
            body = r.request.body
            if isinstance(body, str):
                body = body.encode()
            _save(provider, r.request.method, r.url, r.status_code, r.headers,
                  body if isinstance(body, bytes) else None, content)
        except Exception as e:
            _failed(provider, e)
        return None

    return {"hooks": {"response": [hook]}}


def _failed(provider: str, e: Exception) -> None:
    log(f"• recorder: could not save {provider} response ({type(e).__name__})")


# --- Secrets ------------------------------------------------------------------------------------

def _secrets() -> list[str]:
    """The configured secrets worth scanning for, as they are and with the whitespace the SDKs strip."""
    found: list[str] = []
    for name in SECRET_NAMES:
        value = getattr(config, name, None)
        for v in (value, value.strip() if isinstance(value, str) else None):
            if isinstance(v, str) and len(v) >= MIN_SECRET and v not in found:
                found.append(v)
    return found


def _base64_forms(secret: str) -> set[str]:
    """What `secret` looks like inside a base64 text, whatever its alignment (the text before it is 0, 1 or
    2 bytes past a multiple of three), standard and urlsafe: the characters that don't depend on its
    neighbours."""
    raw, forms = secret.encode(), set()
    for offset in range(3):
        encoded = base64.b64encode(b"\0" * offset + raw).decode().rstrip("=")
        encoded = encoded[math.ceil(offset * 8 / 6):]  # drop the leading characters that hold the prefix's bits (rounded up)
        if (offset + len(raw)) % 3:
            encoded = encoded[:-1]               # and the last one: it holds bits of the byte that follows
        forms.add(encoded)
        forms.add(encoded.replace("+", "-").replace("/", "_"))
    return forms


def _forms(secrets: list[str]) -> list[str]:
    """Every spelling to scan for, longest first (so a long one is replaced whole)."""
    forms: set[str] = set()
    for s in secrets:
        forms |= {s, json.dumps(s, ensure_ascii=False)[1:-1], quote(s, safe=""), quote(s), quote_plus(s)}
        forms |= {f for f in _base64_forms(s) if len(f) >= MIN_FORM}
    return sorted((f for f in forms if len(f) >= MIN_FORM), key=len, reverse=True)


def scrub(text: str, forms: list[str]) -> str:
    for form in forms:
        text = text.replace(form, REDACTED)
    return text


# --- What is saved -------------------------------------------------------------------------------

def redact_url(url: str, provider: str) -> str:
    """The URL without anything that could be a secret: allowlisted query names keep their value, every
    other value is `<redacted>`; an ElevenLabs path's voice id is `<voice_id>`; the path of a host that is not
    the provider's API (a redirect) is `<redacted>`."""
    parts = urlsplit(url)
    path = _VOICE_PATH.sub(r"\1<voice_id>", parts.path) if provider == "elevenlabs" else parts.path
    if parts.hostname != PROVIDER_HOSTS[provider]:
        path = "/" + REDACTED  # not the API: a signed download URL can carry a token in its path
    query = []
    for item in parts.query.split("&") if parts.query else []:
        name, _, value = item.partition("=")
        query.append(f"{name}={value}" if name in QUERY_ALLOWED else f"{name}={REDACTED}")
    host = parts.hostname or ""  # no userinfo, no port
    return f"{parts.scheme}://{host}{path}" + (f"?{'&'.join(query)}" if query else "")


def _headers(headers) -> dict:
    kept = {}
    for name, value in headers.items():
        name = name.lower()
        if name in HEADERS_ALLOWED or "ratelimit" in name:
            kept[name] = value
    return kept


def _stub(data: bytes, content_type, forms: list[str], **extra) -> dict:
    """Hash, length and the first bytes of a body we don't keep. A body that holds a secret loses its head
    as well (the secret could be in the first 32 bytes)."""
    leaked = any(f.encode() in data for f in forms)
    head = b"" if leaked else data[:HEAD_BYTES]
    stub = {"sha256": hashlib.sha256(data).hexdigest(), "length": len(data),
            "head_b64": base64.b64encode(head).decode(), "content_type": content_type, **extra}
    if leaked:
        stub["head_blanked"] = True
    return {"__binary__": stub}


def _base64_stub(value: str, content_type, forms: list[str]) -> dict:
    """The stub of a long base64 string, its statistics over the decoded bytes."""
    text = value.replace("-", "+").replace("_", "/")
    try:
        if len(text.rstrip("=")) % 4 == 1:
            raise ValueError("not a base64 length")
        data = base64.b64decode(text + "=" * (-len(text) % 4), validate=True)
        return _stub(data, content_type, forms, encoding="base64")
    except ValueError:  # a long run of letters that is no base64: its text is the body
        return _stub(value.encode(), content_type, forms, encoding="text")


def compact(value, forms: list[str], mime=None):
    """`value` (parsed JSON) with every long base64 string replaced by a stub."""
    if isinstance(value, dict):
        kind = next((value[k] for k in ("mimeType", "mime_type", "media_type") if isinstance(value.get(k), str)), mime)
        return {k: compact(v, forms, kind) for k, v in value.items()}
    if isinstance(value, list):
        return [compact(v, forms, mime) for v in value]
    if isinstance(value, str) and len(value) >= STUB_MIN_CHARS and _BASE64.fullmatch(value):
        return _base64_stub(value, mime, forms)
    return value


def _body(data: bytes | None, content_type: str | None, forms: list[str], keep_binary_stub: bool):
    """A body as saved: parsed and compacted JSON; a short text; else a binary stub. `None` for no body, and
    (for a request) for a body that isn't JSON."""
    if not data:
        return None
    kind = (content_type or "").split(";")[0].strip().lower()
    binary = kind.startswith(("audio/", "image/", "video/")) or kind == "application/octet-stream"
    if not binary:
        try:
            return compact(json.loads(data), forms)
        except ValueError:  # not JSON (UnicodeDecodeError is a ValueError too)
            pass
    if not keep_binary_stub:
        return None
    if not binary:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        if text is not None and "\0" not in text and len(text) <= TEXT_BODY_MAX:
            return {"__text__": text}
    return _stub(data, content_type, forms)


def _save(provider: str, method: str, url: str, status: int, headers, request_body, response_body) -> None:
    forms = _forms(_secrets())
    clean_url = scrub(redact_url(url, provider), forms)
    record = {"provider": provider, "method": method, "url": clean_url, "status": status,
              "headers": _headers(headers),
              "request": _body(request_body, None, forms, keep_binary_stub=False),
              "response": _body(response_body, headers.get("content-type"), forms, keep_binary_stub=True)}
    text = scrub(json.dumps(record, indent=2, ensure_ascii=False), forms)
    # A secret spread over MIME-wrapped base64 lines (or over JSON-escaped line breaks) is missed above, and the
    # replacements could not be mapped back: refuse to save it.
    flat = text.replace("\\n", "").replace("\\r", "").replace("\n", "").replace("\r", "")
    if any(f in flat for f in forms):
        raise ValueError("a secret is spread over line breaks")
    json.loads(text)  # a secret that stood outside a string could have broken it: then nothing is saved
    slug = re.sub(r"[^A-Za-z0-9]+", "-", urlsplit(clean_url).path).strip("-")[:80]  # from the REDACTED path
    _write(provider, method, slug, text)


def _write(provider: str, method: str, slug: str, text: str) -> None:
    """Put a recording in place WITHOUT replacing anything (a paid answer is never overwritten): write a temp
    file whose name does not end in .json (a `*.json` copy step never takes a half file), then `os.link` it to
    its name, which fails if the name is taken: then the next counter value is tried. Never os.replace."""
    folder = Path(config.BUILD_DIR) / config.RECORDED_DIR / provider
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    for _ in range(ATTEMPTS):
        with _counter_lock:
            n = next(_counter)
        final = folder / f"{stamp}-{os.getpid()}-{n:05d}-{_TOKEN}-{method}-{slug}.json"
        tmp = final.with_name(f"{final.name}.partial-{os.getpid()}-{threading.get_ident()}-{_TOKEN}")
        try:
            tmp.write_text(text, encoding="utf-8")
            os.link(tmp, final)
            return
        except FileExistsError:
            continue
        finally:
            tmp.unlink(missing_ok=True)
    raise FileExistsError(f"{ATTEMPTS} names were taken")
