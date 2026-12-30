"""P0-8: a temporary google-genai Client closes its own HTTP client when it is collected, so
`google_client.make().models.generate_content(...)` failed with "Cannot send a request, as the
client has been closed" before anything was sent, and every still fell back to Manim (D7).

Why nothing caught it: every other test either replaces `google_client.make` with a fake or hands
the SDK an httpx client of the test's own (`httpx_client=mock`), which `Client.close()` leaves
alone. Here the real SDK builds its OWN httpx client and the fake sits below it, at
`httpx.HTTPTransport.handle_request`, above any socket. A second test scans the code for the
pattern."""
import ast
import base64
import json
from pathlib import Path

import httpx
import pytest

import config
from agents import image_agent

ROOT = Path(__file__).resolve().parents[1]
PNG = b"\x89PNG\r\n\x1a\n" + b"synthetic picture bytes"
SCENE = {"id": 1, "concept": "c", "narration": "n", "visual_type": "still", "visual_description": "a dark sky"}


@pytest.fixture
def own_http_client(monkeypatch, socket_refusals):
    """The real google-genai SDK with the HTTP client it builds itself, answering with one picture.
    Yields the list of requests that reached the transport. A socket opened anywhere in the test
    fails it: the fake is below the SDK, so nothing should get that far (the backstop's record, P1-15)."""
    requests = []

    def handle_request(self, request):
        requests.append((request.method, request.url.path))
        body = {"candidates": [{"content": {"role": "model", "parts": [{"inlineData": {
            "mimeType": "image/png", "data": base64.b64encode(PNG).decode()}}]}, "finishReason": "STOP"}]}
        return httpx.Response(200, content=json.dumps(body).encode(), headers={"content-type": "application/json"})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle_request)
    monkeypatch.setattr(config, "GOOGLE_API_KEY", "offline-test")
    yield requests
    assert socket_refusals == [], "the test opened a network connection"


def test_a_still_is_requested_with_the_sdks_own_http_client(real_google, own_http_client, tmp_path):
    out = image_agent._buy(SCENE, tmp_path / "still.png")
    assert out.read_bytes() == PNG
    assert own_http_client == [("POST", f"/v1beta/models/{config.IMAGE_MODEL}:generateContent")]


def test_a_reviewed_still_reaches_the_image_model_through_the_real_sdk(
        real_google, own_http_client, stills_approved, tmp_path):
    """The whole path of a pipeline still: review log, render_still, ledger, then the request."""
    still = image_agent.reviewed_still(SCENE, tmp_path)
    assert still.read_bytes() == PNG and len(own_http_client) == 1


# --- no inline Client in the code ----------------------------------------------------------------

FACTORY_MODULE, FACTORY = "agents.google_client", "make"
GENAI_MODULES = ("google.genai", "google.genai.client")


def inline_uses(source: str) -> list[int]:
    """Lines where an attribute is read off the direct result of the genai Client factory
    (`google_client.make().models`, `genai.Client(...).models`, `getattr(google_client.make(), "models")`): the
    Client is then unreferenced as soon as the attribute is read, and its `__del__` closes the HTTP client it owns.

    The factory is found by import, never by the bare name `make`: other modules have their own.
    - `from agents import google_client [as x]`, `from . import google_client` (a relative import: matched by the
      trailing module name at any level, E9, so an over-match is a false alarm and never a miss),
      `import agents.google_client [as x]`, `from agents.google_client import make [as y]`,
      `from .google_client import make`;
    - `genai.Client`, `from google.genai import Client`, `from google.genai.client import Client`,
      `import google.genai.client` (then `google.genai.client.Client(...)` and `google.genai.Client(...)`).
    The factory is followed through a simple-name assignment in the same module (`f = google_client.make`,
    `f = make`, `gc = google_client`), and through `functools.partial(<factory>, ...)` and an alias of it (P1-18).

    Known limits: an attribute read off a local Client that a function returns; a dict of factories, `attrgetter`,
    an annotated alias (`f: object = make`), a lambda alias (`f = lambda: make()`), `getattr(google_client, "make")()`,
    a tuple alias (`f, g = make, 1`), a factory held as a class attribute, `importlib.import_module`. A rebound
    alias (`f = make` ... `f = something_else`) stays flagged: a false alarm, the safe direction."""
    tree = ast.parse(source)
    modules, funcs = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names = {a.name: a.asname or a.name for a in node.names}
            if node.module in (None, "agents") and "google_client" in names:
                modules.add(names["google_client"])
            if node.module in ("google_client", FACTORY_MODULE) and FACTORY in names:
                funcs.add(names[FACTORY])
            if node.module in GENAI_MODULES and "Client" in names:
                funcs.add(names["Client"])
            if node.module == "google" and "genai" in names:
                modules.add(names["genai"])
            if node.module == "google.genai" and "client" in names:
                modules.add(names["client"])
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name in (FACTORY_MODULE, *GENAI_MODULES):
                    modules.add(a.asname or a.name)
                    if a.asname is None and a.name == "google.genai.client":
                        modules.add("google.genai")  # `import google.genai.client` binds `google` too
                elif a.name == "agents" and a.asname is None:
                    modules.add(FACTORY_MODULE)  # `import agents`, then `agents.google_client.make()`

    def is_factory_ref(f: ast.expr) -> bool:
        if isinstance(f, ast.Name):
            return f.id in funcs
        if isinstance(f, ast.Attribute):
            owner = ast.unparse(f.value)
            # `import google.genai` / `from google import genai`, then `google.genai.client.Client(...)` /
            # `genai.client.Client(...)`: the submodule `client` of a genai module
            return f.attr in (FACTORY, "Client") and (owner in modules or (
                f.attr == "Client" and owner.endswith(".client") and owner[:-len(".client")] in modules))
        # functools.partial(<factory>, ...): calling it makes a Client (pilot_world.py uses this shape)
        return (isinstance(f, ast.Call) and bool(f.args) and ast.unparse(f.func).split(".")[-1] == "partial"
                and is_factory_ref(f.args[0]))

    simple_assigns = [n for n in ast.walk(tree) if isinstance(n, ast.Assign) and len(n.targets) == 1
                      and isinstance(n.targets[0], ast.Name)]
    while True:  # aliases of aliases, in any order in the file
        before = len(modules) + len(funcs)
        for n in simple_assigns:
            if is_factory_ref(n.value):
                funcs.add(n.targets[0].id)
            elif isinstance(n.value, (ast.Name, ast.Attribute)) and ast.unparse(n.value) in modules:
                modules.add(n.targets[0].id)
        if len(modules) + len(funcs) == before:
            break

    def is_factory(call: ast.expr) -> bool:
        return isinstance(call, ast.Call) and is_factory_ref(call.func)

    hits = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and is_factory(n.value):
            hits.append(n.lineno)
        elif (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "getattr"
              and n.args and is_factory(n.args[0])):
            hits.append(n.lineno)
    return hits


BAD = [
    "from agents import google_client\ngoogle_client.make().models.get(model='m')",
    "from agents import google_client as gc\nx = gc.make().files",
    "from agents.google_client import make\nmake(httpx_client=None).models",
    "from agents.google_client import make as mk\nmk().operations",
    "import agents.google_client as g\ng.make().models",
    "import agents.google_client\nagents.google_client.make().models",
    "from google import genai\ngenai.Client(api_key='k').models",
    "import google.genai as genai\ngenai.Client(api_key='k').models",
    "from google.genai import Client\nClient().models",
    # P1-18 (P0-8 review W1)
    "from . import google_client\ngoogle_client.make().models",
    "from .google_client import make\nmake().models",
    "from .. import google_client\ngoogle_client.make().models",
    "from agents import google_client\nf = google_client.make\nf().models",
    "from agents.google_client import make\nf = make\nf().models",
    "from agents.google_client import make\nf = make\ng = f\ng().models",
    "from agents import google_client\ngetattr(google_client.make(), 'models')",
    "from google import genai\ngetattr(genai.Client(), 'files')",
    "import google.genai.client\ngoogle.genai.client.Client(api_key='k').models",
    "from google.genai.client import Client\nClient().models",
    # E11
    "from agents import google_client\ngc = google_client\ngc.make().models",
    "import functools\nfrom agents import google_client\nfunctools.partial(google_client.make, httpx_client=None)().models",
    "from functools import partial\nfrom agents import google_client\nmk = partial(google_client.make, httpx_client=None)\nmk().models",
    "import google.genai.client\ngoogle.genai.Client().models",
    "import agents\nagents.google_client.make().models",
    "from google.genai import client\nclient.Client(api_key='k').models",
    # review a7aae C1: the `client` submodule reached through the genai module
    "import google.genai\ngoogle.genai.client.Client(api_key='k').models",
    "from google import genai\ngenai.client.Client(api_key='k').models",
    "from agents.google_client import make\ndef use():\n    return g().models\ng = f\nf = make",  # chain, out of order
]
GOOD = [
    "from agents import google_client\nc = google_client.make()\nc.models.get(model='m')",
    "from agents import google_client\nwith google_client.make() as c:\n    c.models",
    "from agents import google_client\nclient = google_client.make()",
    "import assembly\nassembly.make().x",        # another module's make
    "def make():\n    return 1\nmake().real",      # a local make
    "from thumbnail import make\nmake().models",  # imported from elsewhere
    # P1-18: a kept client
    "from agents import google_client\nf = google_client.make\nc = f()\nc.models",
    "from agents import google_client\nc = google_client.make()\ngetattr(c, 'models')",
    "from agents import google_client\nf = google_client.make\nwith f() as c:\n    c.models",
    # E10: an alias of another module's make is not the factory
    "import assembly\nf = assembly.make\nf().x",
    "from thumbnail import make\nf = make\nf().models",
    "import functools\nimport assembly\nfunctools.partial(assembly.make)().x",
    "from . import thumbnail\nthumbnail.make().models",
    "import google.genai\nc = google.genai.client.Client(api_key='k')\nc.models",
    "import other\nother.client.Client().models",
]


def test_the_scanner_flags_inline_clients_and_only_those():
    assert [s for s in BAD if not inline_uses(s)] == [], "missed"
    assert [s for s in GOOD if inline_uses(s)] == [], "false alarm"


def test_no_genai_client_is_used_inline_anywhere_in_the_code():
    files = [p for d in ("agents", "scripts") for p in (ROOT / d).rglob("*.py")] + list(ROOT.glob("*.py"))
    assert files, "found no code to scan"
    hits = {str(p.relative_to(ROOT)): inline_uses(p.read_text()) for p in files}
    assert not {k: v for k, v in hits.items() if v}, "keep the Client in a variable for the whole call (P0-8)"
