"""P1-15: every offline test runs under a network backstop (conftest `offline`). Nothing resolves or sends to a
host that is not this machine, whatever the test asked for, and a refusal the code swallowed still fails the test
at teardown.

Why a backstop: the `offline` fixture blocks the SDK entry points it knows, and the per-test socket guards covered
only the tests that asked for one, and only `connect` (the P0-8 review found a DNS lookup a connect-only guard lets
through). This container also sets HTTPS_PROXY to a loopback address: a client that goes through it connects to
loopback and is let out by the proxy, so "loopback is fine" is not enough (E1)."""
import errno
import functools
import os
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx
import pytest
from conftest import (
    _PROXY_VARS,
    _REAL_SOCKET,
    SocketOpened,
    _install_backstop,
    _is_local_name,
    _proxy_ports,
    expect_socket_refusals,
)

ROOT = Path(__file__).resolve().parents[1]
CASES = Path(__file__).with_name("backstop_probe_cases.py")
TEST_NET = "192.0.2.1"  # TEST-NET-1 (RFC 5737): never routed


@pytest.fixture(scope="module", autouse=True)
def proxy_listener():
    """A loopback listener, and every proxy variable pointing at it, in place BEFORE `offline` runs for each test
    here (a module-scoped fixture is set up first). `offline` reads them, refuses connects to the port, and removes
    the variables. A connection that reaches the listener is the proof of a hole: nothing accepts it, a test looks."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)
    srv.setblocking(False)
    url = f"http://127.0.0.1:{srv.getsockname()[1]}"
    with pytest.MonkeyPatch.context() as mp:
        for name in _PROXY_VARS:
            mp.setenv(name, url)
        yield SimpleNamespace(sock=srv, url=url, port=srv.getsockname()[1])
    srv.close()


def nothing_connected(listener):
    with pytest.raises(BlockingIOError):
        listener.sock.accept()


def closed_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# --- row 1, 2: a public host or IP -----------------------------------------------------------------------------

def test_a_public_host_name_is_refused_at_getaddrinfo_and_nothing_is_opened():
    with expect_socket_refusals() as seen:
        with pytest.raises(SocketOpened):
            socket.create_connection(("example.com", 443), timeout=1)
    assert seen == [("getaddrinfo", "example.com")], "refused at the lookup, before any socket was made"


def test_a_public_ip_is_refused_both_at_getaddrinfo_and_at_connect():
    """E3: create_connection asks getaddrinfo even for an IP literal; a socket's own connect is the other door."""
    with expect_socket_refusals() as seen:
        with pytest.raises(SocketOpened):
            socket.create_connection((TEST_NET, 80), timeout=1)
        with socket.socket() as s, pytest.raises(SocketOpened):
            s.connect((TEST_NET, 80))
        with socket.socket() as s, pytest.raises(SocketOpened):
            s.connect_ex((TEST_NET, 80))
    assert seen == [("getaddrinfo", TEST_NET), ("connect", (TEST_NET, 80)), ("connect_ex", (TEST_NET, 80))]


def test_an_ipv6_address_that_is_not_loopback_is_refused():
    """The guard reads the socket's `family` and the address, and refuses before the kernel is asked, so a stand-in
    with family AF_INET6 shows it on a machine without IPv6 (this container has none)."""
    v6 = SimpleNamespace(family=socket.AF_INET6)
    with expect_socket_refusals() as seen:
        for address in (("2001:db8::1", 80, 0, 0), ("::ffff:192.0.2.1", 80, 0, 0), ("fe80::1%lo", 80, 0, 0)):
            with pytest.raises(SocketOpened):
                socket.socket.connect(v6, address)
    assert [target[0] for _, target in seen] == ["2001:db8::1", "::ffff:192.0.2.1", "fe80::1%lo"]


def test_a_host_name_in_connect_is_refused_before_the_C_lookup_and_never_passes_on_a_parse_error():
    """E2: a name that is not an IP and not `localhost` is refused at connect, not let through because
    ip_address() raised ValueError."""
    names = ["example.com", "not an ip", "999.1.1.1", "localhost.example.com", "127.0.0.1.example.com", ""]
    with expect_socket_refusals() as seen:
        for name in names:
            with socket.socket() as s, pytest.raises(SocketOpened):
                s.connect((name, 80))
    assert [target[0] for _, target in seen] == names


def test_a_non_loopback_address_that_names_this_machine_is_refused_too():
    """0.0.0.0 reaches this machine on Linux, but it is no loopback literal: strict is the safe side."""
    with expect_socket_refusals() as seen:
        with socket.socket() as s, pytest.raises(SocketOpened):
            s.connect(("0.0.0.0", 80))
    assert seen == [("connect", ("0.0.0.0", 80))]


# --- row 3: swallowed --------------------------------------------------------------------------------------------

@functools.cache
def run_cases():
    """One pytest subprocess for the three cases in backstop_probe_cases.py: its output, by test."""
    env = {k: v for k, v in os.environ.items() if k not in _PROXY_VARS}
    done = subprocess.run([sys.executable, "-m", "pytest", str(CASES), "-o", "addopts=", "-q", "-rA", "--no-header",
                           "-p", "no:cacheprovider", "-p", "no:randomly"], capture_output=True, text=True,
                          timeout=240, cwd=ROOT, env=env)
    return done.stdout


def outcome(out, name, status):
    lines = [line for line in out.splitlines() if line.startswith(status + " ") and f"::{name}" in line]
    return lines[0] if lines else None


def error_text(out, name, phase):
    """The report of an error in a test's `phase` (setup or teardown): the lines under its header."""
    lines = out.splitlines()
    for i, line in enumerate(lines):
        if f"ERROR at {phase} of {name}" in line:
            return " ".join(lines[i + 1:i + 3])
    return None


def test_a_test_that_swallows_the_refusal_fails_at_teardown():
    out = run_cases()
    assert outcome(out, "test_0_a_clean_test_passes", "PASSED"), out[-2000:]
    assert outcome(out, "test_1_swallows_the_refusal", "PASSED"), "its own body passes: it swallowed the error"
    error = error_text(out, "test_1_swallows_the_refusal", "teardown")
    assert error and "test_1_swallows_the_refusal resolved or connected off-host" in error, out[-2000:]
    assert "example.com" in error and "or a thread" not in error, "a refusal on the main thread is the test's own"


def test_a_refusal_left_in_the_record_by_a_thread_fails_the_next_test_and_names_it():
    """E7: never cleared silently; but not left to fail every test after either."""
    out = run_cases()
    error = error_text(out, "test_3_is_the_test_after_the_leak", "setup")
    assert error and "a thread of an earlier test" in error and TEST_NET in error, out[-2000:]
    assert "test_2_leaves_a_thread_that_connects_after_its_teardown" in error, "W1: names the test that was running"
    assert outcome(out, "test_4_passes_again_after_the_leak_was_reported", "PASSED"), out[-2000:]


def test_a_pilot_world_fails_its_own_teardown_on_a_refusal():
    """E4: pilot_world's guard was a patch of its own that nothing ever asserted; now `world.sockets` is the
    backstop's record and the world fixture asserts it, apart from the backstop's own check."""
    out = run_cases()
    assert outcome(out, "test_6_a_pilot_world_asserts_the_backstops_record", "PASSED"), out[-2000:]
    start = out.index("ERROR at teardown of test_6_a_pilot_world_asserts_the_backstops_record")
    report = out[start:out.index("= PASSES =") if "= PASSES =" in out[start:] else None]
    assert "the test opened a network connection" in report and "example.org" in report, report[-2000:]


def test_a_thread_left_by_an_earlier_test_is_not_blamed_on_the_test_that_was_running():
    """W1: the refusal came on a thread while test_8 was running. The report names test_8 'or a thread an earlier
    test left running' and shows the refused address."""
    out = run_cases()
    assert outcome(out, "test_7_leaves_a_thread_waiting", "PASSED"), out[-2000:]
    assert outcome(out, "test_8_is_running_when_the_thread_of_test_7_is_refused", "PASSED"), out[-2000:]
    error = error_text(out, "test_8_is_running_when_the_thread_of_test_7_is_refused", "teardown")
    assert error and "test_8_is_running_when_the_thread_of_test_7_is_refused, or a thread an earlier test left running" \
        in error and TEST_NET in error, out[-2000:]


# --- row 5: a live test --------------------------------------------------------------------------------------------

def test_a_live_test_sees_the_real_unpatched_functions():
    assert outcome(run_cases(), "test_5_a_live_test_sees_the_real_socket_functions", "PASSED"), run_cases()[-2000:]


def test_an_offline_test_sees_patched_functions():
    """The other half of the identity check above, so it cannot pass for an untouched module."""
    assert socket.socket.connect is not _REAL_SOCKET.connect
    assert socket.socket.connect_ex is not _REAL_SOCKET.connect_ex
    assert socket.socket.sendto is not _REAL_SOCKET.sendto
    assert socket.socket.sendmsg is not _REAL_SOCKET.sendmsg
    assert socket.getaddrinfo is not _REAL_SOCKET.getaddrinfo


# --- row 4: what stays allowed --------------------------------------------------------------------------------------

def test_loopback_passes_the_guard_and_reaches_the_kernel():
    """A closed loopback port answers ConnectionRefusedError: the backstop let it through."""
    port = closed_port()
    with socket.socket() as s, pytest.raises(ConnectionRefusedError):
        s.connect(("127.0.0.1", port))
    with socket.socket() as s:
        assert s.connect_ex(("127.0.0.1", port)) == errno.ECONNREFUSED
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", port), timeout=1)
    with socket.socket() as s, pytest.raises(ConnectionRefusedError):
        s.connect(("localhost", port))  # the name `localhost` is allowed too, at connect and at getaddrinfo


def test_a_loopback_server_and_client_talk():
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        with socket.create_connection(srv.getsockname(), timeout=2) as client:
            peer, _ = srv.accept()
            with peer:
                client.sendall(b"ping")
                assert peer.recv(4) == b"ping"


def test_which_names_are_this_machine():
    for name in ("localhost", "LocalHost", "localhost.", b"localhost", "127.0.0.1", "127.8.9.10", "::1", "::ffff:127.0.0.1",
                 "::1%lo", b"::1"):
        assert _is_local_name(name), name
    for name in ("example.com", "192.0.2.1", "0.0.0.0", "::", "2001:db8::1", "::ffff:192.0.2.1", "", "1", "localhost.x.com",
                 "not an ip", None, 127, b"\xff\xfe"):
        assert not _is_local_name(name), name


def test_an_ipv6_loopback_literal_passes_the_guard():
    try:
        s = socket.socket(socket.AF_INET6)
    except OSError:
        pytest.skip("no IPv6 on this machine")
    with s:
        try:
            s.connect(("::1", closed_port(), 0, 0))
        except OSError:
            pass  # refused by the kernel, or no ::1: either way the guard did not raise SocketOpened


def test_an_af_unix_socket_works(tmp_path):
    path = str(tmp_path / "s")
    with socket.socket(socket.AF_UNIX) as srv:
        srv.bind(path)
        srv.listen(1)
        with socket.socket(socket.AF_UNIX) as client:
            client.connect(path)
            peer, _ = srv.accept()
            with peer:
                client.sendall(b"hi")
                assert peer.recv(2) == b"hi"


def test_getaddrinfo_allows_this_machine_in_any_spelling_and_refuses_everything_else():
    for host in ("localhost", b"localhost", "LOCALHOST", "127.0.0.1", b"127.0.0.1", "::1", "127.1.2.3", None):
        assert socket.getaddrinfo(host, 80), host  # E3: bytes too
    for host in ("", b""):  # let through to the real lookup, which has its own answer for an empty name
        try:
            socket.getaddrinfo(host, 80)
        except socket.gaierror:
            pass
    with expect_socket_refusals() as seen:
        for host in ("example.com", b"example.com", TEST_NET, "localhost.example.com", "10.0.0.1", "::ffff:10.0.0.1"):
            with pytest.raises(SocketOpened):
                socket.getaddrinfo(host, 80)
    assert [host for _, host in seen] == ["example.com", b"example.com", TEST_NET, "localhost.example.com",
                                          "10.0.0.1", "::ffff:10.0.0.1"]


# --- E8: datagrams --------------------------------------------------------------------------------------------------

def test_a_udp_datagram_to_another_host_is_refused_and_to_loopback_is_not():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as u:
        assert u.sendto(b"x", ("127.0.0.1", closed_port())) == 1
        assert u.sendto(b"x", 0, ("127.0.0.1", closed_port())) == 1
        with expect_socket_refusals() as seen:
            with pytest.raises(SocketOpened):
                u.sendto(b"x", (TEST_NET, 9))
            with pytest.raises(SocketOpened):
                u.sendto(b"x", 0, (TEST_NET, 9))
            with pytest.raises(SocketOpened):
                u.sendmsg([b"x"], [], 0, (TEST_NET, 9))
            with pytest.raises(SocketOpened):
                u.connect((TEST_NET, 9))
    assert [kind for kind, _ in seen] == ["sendto", "sendto", "sendmsg", "connect"]


# --- E1: the proxy ----------------------------------------------------------------------------------------------------

def test_the_proxy_variables_are_gone_for_the_test(proxy_listener):
    """The listener's module fixture set all six before `offline` ran; `offline` removed them."""
    assert {name for name in _PROXY_VARS if name in os.environ} == set()


def test_the_proxy_port_is_refused_on_any_loopback_name_for_connect_and_connect_ex(proxy_listener):
    """S1: not only ("127.0.0.1", port). The listener's own port: the environment's real proxy is never used."""
    port = proxy_listener.port
    with expect_socket_refusals() as seen:
        for host in ("127.0.0.2", "localhost", "127.0.0.1", "::ffff:127.0.0.1"):
            with socket.socket() as s, pytest.raises(SocketOpened):
                s.connect((host, port))
            with socket.socket() as s, pytest.raises(SocketOpened):
                s.connect_ex((host, port))
    assert seen == [(kind, (host, port)) for host in ("127.0.0.2", "localhost", "127.0.0.1", "::ffff:127.0.0.1")
                    for kind in ("connect", "connect_ex")]
    nothing_connected(proxy_listener)


def test_a_real_httpx_client_with_a_loopback_proxy_is_refused_at_the_proxy(proxy_listener):
    """A client built before the variables were removed (llm builds its own at import) still has the proxy.
    Its connect goes to loopback: the port is what is refused."""
    port = proxy_listener.port
    with httpx.Client(proxy=proxy_listener.url, trust_env=False, timeout=2) as client, expect_socket_refusals() as seen:
        with pytest.raises(SocketOpened):
            client.get("https://example.com/")
    assert seen == [("connect", ("127.0.0.1", port))]
    nothing_connected(proxy_listener)


def test_a_real_httpx_client_without_a_proxy_is_refused_at_the_lookup(proxy_listener):
    with httpx.Client(timeout=2) as client, expect_socket_refusals() as seen:
        with pytest.raises(SocketOpened):
            client.get("https://example.com/")
    assert seen == [("getaddrinfo", "example.com")]
    nothing_connected(proxy_listener)


def test_a_real_anthropic_client_is_refused_with_and_without_the_proxy(real_anthropic, proxy_listener, monkeypatch):
    port = proxy_listener.port
    for name in ("NO_PROXY", "no_proxy"):  # this container lists api.anthropic.com there: the SDK would bypass the proxy
        monkeypatch.delenv(name, raising=False)
    ask = dict(model="claude-sonnet-5", max_tokens=1, messages=[{"role": "user", "content": "hi"}])
    plain = anthropic.Anthropic(api_key="offline-test", max_retries=0, timeout=2)
    through_proxy = anthropic.Anthropic(api_key="offline-test", max_retries=0, timeout=2,
                                        http_client=anthropic.DefaultHttpxClient(proxy=proxy_listener.url,
                                                                                 trust_env=False))
    with expect_socket_refusals() as seen:
        with pytest.raises(SocketOpened):
            plain.messages.create(**ask)
        with pytest.raises(SocketOpened):
            through_proxy.messages.create(**ask)
    assert seen == [("getaddrinfo", "api.anthropic.com"), ("connect", ("127.0.0.1", port))]
    nothing_connected(proxy_listener)


def test_which_proxy_ports_are_read_from_the_environment():
    read = lambda **env: _proxy_ports(env)  # noqa: E731
    assert read(HTTPS_PROXY="http://127.0.0.1:3128") == {3128}
    assert read(https_proxy="http://user:pw@localhost:8080/") == {8080}
    assert read(ALL_PROXY="127.0.0.1:1081") == {1081}, "no scheme"
    assert read(http_proxy="http://127.0.0.1") == {80} and read(HTTPS_PROXY="https://127.0.0.1") == {443}
    assert read(HTTPS_PROXY="http://[::1]:9999") == {9999}
    for scheme in ("socks4", "socks4a", "socks5", "socks5h", "socks"):  # S3: socks has its own default port
        assert read(ALL_PROXY=f"{scheme}://127.0.0.1") == {1080}, scheme
    assert read(HTTPS_PROXY="http://proxy.corp:3128", HTTP_PROXY="", ALL_PROXY="http://127.0.0.1:bad") == set()
    assert read(NO_PROXY="127.0.0.1:1", HTTPS_PROXY_FILE="x") == set()


# --- row 6: the guards share the record ---------------------------------------------------------------------------------

def test_no_network_and_the_hand_made_guards_use_the_backstops_record(no_network, socket_refusals):
    assert no_network is socket_refusals
    with expect_socket_refusals():
        with pytest.raises(SocketOpened):
            socket.create_connection(("example.com", 443), timeout=1)
        assert [(r.kind, r.target) for r in no_network] == [("getaddrinfo", "example.com")], "one record: what the fixture counts is the backstop's"
    assert no_network == []


def test_expect_socket_refusals_takes_out_only_its_own_and_needs_at_least_one():
    with expect_socket_refusals() as outer:
        with pytest.raises(SocketOpened):
            socket.getaddrinfo("outer.example", 80)
        with expect_socket_refusals() as inner:
            with pytest.raises(SocketOpened):
                socket.getaddrinfo("inner.example", 80)
        assert inner == [("getaddrinfo", "inner.example")]
        from conftest import _REFUSALS
        assert [(r.kind, r.target) for r in _REFUSALS] == [("getaddrinfo", "outer.example")]
    assert outer == [("getaddrinfo", "outer.example")]
    with pytest.raises(AssertionError, match="expected to be refused"):
        with expect_socket_refusals():
            pass


# --- row 7: documented limits -----------------------------------------------------------------------------------------------

def test_the_known_limits_are_in_the_backstops_docstring():
    doc = " ".join(_install_backstop.__doc__.split()).lower()
    for limit in ("subprocesses", "module- and session-scoped", "gethostbyname", "getfqdn", "ffmpeg", "between tests",
                  "_socket"):
        assert limit in doc, limit
    from test_genai_lifetime import inline_uses
    scanner = " ".join(inline_uses.__doc__.split())
    for limit in ("lambda", "importlib", "tuple alias", "class attribute", "dict of factories"):
        assert limit in scanner, limit
