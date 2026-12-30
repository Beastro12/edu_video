"""Cases that tests/test_network_backstop.py runs in a subprocess (not collected by the suite itself: the name
does not start with test_). They are about what the autouse network backstop (conftest `offline`, P1-15) does to a
test that goes wrong, which a test cannot see from inside the test it is judging.

1. `test_1`: swallows the SocketOpened it was raised. It passes in its own body, and the backstop fails it at teardown.
2. `test_2`: leaves a thread that connects off-host after the test's teardown. `test_3` (the next test) must then
   fail at setup and name the leak; `test_4` must pass again, since the leak was taken out of the record.
3. `test_5`: marked live. It sees the real, unpatched socket functions.
5. `test_7`, `test_8` (W1): a thread test_7 leaves is refused while test_8's body runs. test_8's teardown error must
   name test_8 "or a thread an earlier test left running".
4. `test_6`: a pilot world whose test swallows a refusal. The world fixture asserts the backstop's record (E4)."""
import socket
import threading

import conftest
import pytest
from pilot_world import world_fixture  # noqa: F401


def test_0_a_clean_test_passes():
    assert socket.getaddrinfo("localhost", 80)


def test_1_swallows_the_refusal():
    try:
        socket.create_connection(("example.com", 443), timeout=1)
    except BaseException:  # noqa: BLE001, S110 - the point of the case
        pass


def test_2_leaves_a_thread_that_connects_after_its_teardown(monkeypatch):
    go, done = threading.Event(), threading.Event()

    def late():
        go.wait(30)
        try:
            socket.create_connection(("192.0.2.1", 80), timeout=1)
        except BaseException:  # noqa: BLE001
            pass
        done.set()

    threading.Thread(target=late, daemon=True).start()
    undo = monkeypatch.undo

    def release_then_undo():
        # monkeypatch is torn down after `offline`, so the backstop's teardown check has passed; its patches are
        # still in place for this one connect, which lands in the record between this test and the next
        go.set()
        done.wait(30)
        undo()

    monkeypatch.undo = release_then_undo


def test_3_is_the_test_after_the_leak():
    pass


def test_4_passes_again_after_the_leak_was_reported():
    assert socket.getaddrinfo("localhost", 80)


@pytest.mark.live
def test_5_a_live_test_sees_the_real_socket_functions():
    real = conftest._REAL_SOCKET
    assert socket.socket.connect is real.connect
    assert socket.socket.connect_ex is real.connect_ex
    assert socket.socket.sendto is real.sendto
    assert socket.socket.sendmsg is real.sendmsg
    assert socket.getaddrinfo is real.getaddrinfo


def test_6_a_pilot_world_asserts_the_backstops_record(world):
    assert world.sockets is conftest._REFUSALS
    try:
        socket.create_connection(("example.org", 443), timeout=1)
    except BaseException:  # noqa: BLE001
        pass


LATE = {}


def test_7_leaves_a_thread_waiting():
    go, done = threading.Event(), threading.Event()

    def late():
        go.wait(30)
        try:
            socket.create_connection(("192.0.2.1", 80), timeout=1)
        except BaseException:  # noqa: BLE001
            pass
        done.set()

    LATE.update(go=go, done=done)
    threading.Thread(target=late, daemon=True).start()


def test_8_is_running_when_the_thread_of_test_7_is_refused():
    LATE["go"].set()
    assert LATE["done"].wait(30)
