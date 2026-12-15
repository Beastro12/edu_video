"""Fakes below the three HTTP stacks, shared by tests/test_recorder.py and tests/test_contract.py (D30):
the real SDKs (and `requests`) run, and the answer is made where the request would leave the process:
`httpx.HTTPTransport.handle_request` (google-genai), `httpx2.HTTPTransport.handle_request` (anthropic) and
`requests.adapters.HTTPAdapter.send` (ElevenLabs). Use them with the `no_network` fixture (conftest), so
a socket opened anywhere fails the test."""
import httpx
import httpx2
import requests
from requests.structures import CaseInsensitiveDict


def fake_httpx(monkeypatch, handler):
    """google-genai's httpx: `handler(request)` returns an httpx.Response or raises."""
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda self, request: handler(request))


def fake_httpx2(monkeypatch, handler):
    """The Anthropic SDK's httpx2: `handler(request)` returns an httpx2.Response or raises."""
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", lambda self, request: handler(request))


def requests_response(request, status: int, content: bytes = b"", headers: dict | None = None) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r._content = content
    r.headers = CaseInsensitiveDict(headers or {})
    r.url = request.url
    r.request = request
    r.reason = "x"
    return r


def fake_requests(monkeypatch, handler):
    """ElevenLabs' `requests` (with `real_requests`): `handler(prepared_request)` returns a requests.Response
    (see requests_response) or raises. The response hooks of the call still run, as in a real send."""
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", lambda self, request, **kwargs: handler(request))
