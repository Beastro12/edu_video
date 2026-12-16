"""Two cases that test_pilot_gate.py runs in a subprocess, not collected by the suite itself (the name does not
start with test_). The first fails on purpose while a pipeline run is paused inside a provider call; the second
says whether that run's thread is still there (S6: a test that fails must not leave a run behind for the next)."""
import threading

from pilot_world import Pause, world_fixture  # noqa: F401


def test_1_fails_while_a_run_is_paused_in_a_provider_call(world):
    out = world.make("1")
    stop = world.hooks["tts"] = Pause()
    world.start(*world.pilot_argv(out))
    stop.wait_reached()
    raise AssertionError("failing on purpose with the run paused")


def test_2_no_run_thread_is_left_behind():
    left = [t.name for t in threading.enumerate() if t.name == "pilot-world-run" and t.is_alive()]
    assert not left, f"a run of the previous test is still going: {left}"
