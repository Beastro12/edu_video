"""Adversary tests for P3-10 (recorder.py, RECORD_LIVE=1): three sequences the implementer did not run (a4d3f).

The first two are the adversary's, unchanged. The third is adapted (E3): it runs pytest itself under RECORD_LIVE=1, so it
exercises conftest's offline fixture and not a bare flip of `config.RECORD_LIVE`.

Offline only: the fakes sit below the HTTP stacks (tests/netfakes.py) and the `rec` fixture turns recording on
with dummy secrets. The subprocess test imports the real module with RECORD_LIVE=1 and sends nothing."""
import datetime
import itertools
import json
import os
from pathlib import Path

import httpx
import pytest
from netfakes import fake_httpx
from test_recorder import files, rec, run_pytest  # noqa: F401  (rec is a fixture)

import recorder

URL = "https://generativelanguage.googleapis.com/v1beta/models/m:generateContent"


class SameSecond(datetime.datetime):
    """Every stamp is the same UTC second, as on a restart within one second."""

    @classmethod
    def now(cls, tz=None):
        return datetime.datetime(2026, 11, 1, 12, 0, 0, tzinfo=tz)


def test_a_restart_in_the_same_second_under_the_same_pid_keeps_the_recording_made_before_the_crash(rec, monkeypatch):
    # Invariant: a recording is never overwritten (a paid response is kept). Sequence: run 1 records "first" and
    # dies; run 2 starts within the same second as the same pid (a container's pid 1 is always the same), its
    # counter starts again at 1, and it records "second". The name is <stamp>-<pid>-<counter>-..., so run 2's
    # first file is named as run 1's first file was.
    monkeypatch.setattr(recorder, "datetime", SameSecond)
    monkeypatch.setattr(os, "getpid", lambda: 1)
    answer = ["first"]
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, json={"answer": answer[0]}))

    monkeypatch.setattr(recorder, "_counter", itertools.count(1))  # run 1
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).post(URL, json={"n": 1})

    answer[0] = "second"
    monkeypatch.setattr(recorder, "_counter", itertools.count(1))  # run 2, after the crash
    httpx.Client(event_hooks=recorder.httpx_hooks("google")).post(URL, json={"n": 2})

    answers = sorted(json.loads(p.read_text())["response"]["answer"] for p in files(rec, "google"))
    assert answers == ["first", "second"], f"the rerun overwrote a recording: {[p.name for p in files(rec, 'google')]}"


class Killed(BaseException):
    """A kill: not an Exception, so no hook or SDK retry catches it."""


def test_a_kill_mid_write_leaves_no_half_file_that_a_later_listing_or_copy_takes_as_a_recording(rec, monkeypatch):
    # Invariant (atomic_output: "a crash never leaves a half-written file that later looks cached"; the README
    # copies build/recorded/*.json into tests/fixtures/live/). Sequence: run 1 is killed halfway through writing
    # its file, and a kill runs no cleanup, so the .partial- file stays; run 2 records normally; then every *.json
    # under build/recorded must parse.
    real_write, real_unlink = Path.write_text, Path.unlink
    killing = {"on": True}

    def write_text(self, data, *args, **kwargs):
        if killing["on"] and ".partial-" in self.name:
            real_write(self, data[: len(data) // 2], *args, **kwargs)
            raise Killed()
        return real_write(self, data, *args, **kwargs)

    def unlink(self, *args, **kwargs):
        if killing["on"] and ".partial-" in self.name:
            return  # SIGKILL: the cleanup in atomic_output never runs
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", write_text)
    monkeypatch.setattr(Path, "unlink", unlink)
    fake_httpx(monkeypatch, lambda request: httpx.Response(200, json={"answer": "x" * 50}))
    client = httpx.Client(event_hooks=recorder.httpx_hooks("google"))

    with pytest.raises(Killed):
        client.post(URL, json={"n": 1})

    killing["on"] = False
    client.post(URL, json={"n": 2})

    for p in files(rec):
        json.loads(p.read_text())  # a half file must not look like a recording


def test_the_module_client_is_plain_in_an_offline_test():
    """Run by the next test with RECORD_LIVE=1 exported at import."""
    import agents.llm as llm

    assert not any(llm._client._client.event_hooks.values()), "llm._client still carries the recorder's hooks"


def test_an_exported_record_live_at_import_leaves_the_module_client_hooked_for_the_offline_run():
    # Invariant (spec P3-10, Off by default; design-check 7): with RECORD_LIVE not 1 the clients are built exactly
    # as today, and an exported RECORD_LIVE=1 cannot change `make check`. Sequence: a pytest run with RECORD_LIVE=1
    # imports agents.llm while collecting (its module-level `_client = make_client()` runs then, hooked), and
    # conftest's offline fixture turns recording off for the test. On 844ad9d the client stayed hooked.
    done = run_pytest("tests/test_adversary_p3_10.py::test_the_module_client_is_plain_in_an_offline_test", RECORD_LIVE="1")
    assert done.returncode == 0 and "1 passed" in done.stdout, done.stdout[-2000:] + done.stderr[-2000:]
