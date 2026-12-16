"""Adversary for P1-23: three sequences the implementer's cases do not run. The invariant: a build whose script was
written WITH a brief is never stamped "none", and its Sources never leave the description without a word.

Adapted for fix round 1 (design check E6): test 1's precondition is S = key (the brief is now kept at the stamp, so
brief.md is there), with a variant that forces the one-write window; test 2 pastes the message's last line (the command
is printed last, alone); test 3 keeps its sequence but the "delete brief.md" way out is no longer printed."""
import subprocess
import sys
from pathlib import Path

import pytest
from test_brief import BRIEF, BRIEF_BLOCK, brief_file, build, calls, rerun, run_cli  # noqa: F401
from test_odd_briefs import briefed, usage_error

import agents.script_agent as script_agent
import config
import pipeline
from utils import brief_key

ROOT = Path(__file__).resolve().parent.parent
BRIEF_FILE, BRIEF_KEY_FILE = config.BRIEF_FILE, config.BRIEF_KEY_FILE

FIXTURES = (build, calls)  # imported for pytest; naming them keeps ruff from F811


def dies_in_the_outline(monkeypatch):
    fake = script_agent.structured  # the calls fixture's fake: it records and answers

    def dies(system, prompt, tool, schema, max_tokens=8000):
        if tool == "outline":
            raise RuntimeError("crash: the process died in the outline call")
        return fake(system, prompt, tool, schema, max_tokens)

    monkeypatch.setattr(script_agent, "structured", dies)
    return fake


@pytest.mark.parametrize("window", [False, True], ids=["brief-kept-at-the-stamp", "keep_brief-never-ran"])
def test_a_crash_in_the_outline_call_then_a_rerun_without_brief_never_stamps_none(
        tmp_path, monkeypatch, calls, build, window):
    """Sequence: run 1 with --brief stamps the build, then dies in its outline call. Run 2 is the same command without
    --brief. Invariant: run 2 does not stamp "none" over the brief run 1 was made with: it is refused, or it goes on
    with the brief. With the brief kept at the stamp (fix 1) run 2 goes on briefed; with the window forced open
    (keep_brief raising: S = key, no brief.md) it is refused, early."""
    fake, real_keep = dies_in_the_outline(monkeypatch), pipeline.keep_brief
    if window:
        monkeypatch.setattr(pipeline, "keep_brief", lambda brief, work: (_ for _ in ()).throw(RuntimeError("crash: keep")))
    with pytest.raises(RuntimeError, match="crash"):
        run_cli(monkeypatch, "topic", "--brief", brief_file(tmp_path, BRIEF), "--script-only")
    assert (build / BRIEF_KEY_FILE).read_text() == brief_key(BRIEF)
    assert not (build / "outline.json").exists()
    assert (build / BRIEF_FILE).exists() is not window

    monkeypatch.setattr(pipeline, "keep_brief", real_keep)
    monkeypatch.setattr(script_agent, "structured", fake)  # the `calls` fixture's fake again
    n = len(calls)
    try:
        rerun(monkeypatch)
        refused = False
    except (RuntimeError, SystemExit):
        refused = True
    stamp = (build / BRIEF_KEY_FILE).read_text().strip()
    assert stamp != "none", "run 2 stamped none over the brief run 1 was made with"
    assert refused is window
    assert refused or all(BRIEF_BLOCK in p for _, _, p in calls[n:]), "run 2 went on without the brief"


def test_the_way_out_run_literally_from_a_build_under_a_folder_with_a_space_restores_the_stamp(
        tmp_path, monkeypatch, calls, capsys):
    """Sequence: run 1 with --brief; brief.key becomes a link to nothing; run 2 refuses with the printed way out.
    The person deletes brief.key and runs the printed command in a shell, with the build under a folder whose name has a
    space. Invariant: the way out restores the stamp, and the next run without --brief goes on with the kept brief."""
    monkeypatch.setattr(config, "BUILD_DIR", str(tmp_path / "my builds"))  # a folder name with a space
    build = Path(config.BUILD_DIR) / "topic"
    run_cli(monkeypatch, "topic", "--brief", brief_file(tmp_path, BRIEF), "--script-only")
    (build / BRIEF_KEY_FILE).unlink()
    (build / BRIEF_KEY_FILE).symlink_to(build / "nowhere")
    capsys.readouterr()
    last = usage_error(capsys, "--script-only", monkeypatch=monkeypatch)

    (build / BRIEF_KEY_FILE).unlink()  # the way out, step one
    command = last.splitlines()[-1].replace("python -c", f"'{sys.executable}' -c", 1)  # the printed command: the last line
    subprocess.run(command, shell=True, cwd=ROOT, capture_output=True, text=True, timeout=60)  # the person's paste

    assert (build / BRIEF_KEY_FILE).read_text() == brief_key(BRIEF), "the printed command, run as printed, wrote the key"
    capsys.readouterr()
    rerun(monkeypatch)
    assert "using the one this script was written with" in capsys.readouterr().out
    assert (build / BRIEF_KEY_FILE).read_text() == brief_key(BRIEF)


def test_deleting_brief_md_on_a_briefed_build_is_not_offered_and_is_refused_if_done_anyway(
        tmp_path, monkeypatch, calls, build, capsys):
    """Sequence: run 1 with --brief; brief.key is deleted; run 2 is refused by E1, whose one way out is to restore the
    stamp (the 'delete brief.md' way out, which dropped a real brief, is gone). The person restores it, then deletes
    brief.md anyway; run 3 is the same command without --brief. Invariant: run 3 does not stamp "none" over a script
    written with BRIEF: it is refused, early (row 6).
    (Both files deleted by hand is a build with neither: D23's builds from before briefs; nothing can tell them apart.)"""
    briefed(tmp_path, monkeypatch)
    (build / BRIEF_KEY_FILE).unlink()
    last = usage_error(capsys, "--script-only", monkeypatch=monkeypatch)
    assert "delete brief.md" not in last and "really was written without a brief" not in last
    command = last.splitlines()[-1].replace("python -c", f"'{sys.executable}' -c", 1)
    subprocess.run(command, shell=True, cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert (build / BRIEF_KEY_FILE).read_text() == brief_key(BRIEF)
    (build / BRIEF_FILE).unlink()
    report = (build / "run_report.md").read_text()
    capsys.readouterr()

    refusal = usage_error(capsys, "--script-only", monkeypatch=monkeypatch)

    assert (build / BRIEF_KEY_FILE).read_text() == brief_key(BRIEF), "never stamped none"
    assert "stamped with a brief" in refusal and "rerun with --brief" in refusal
    assert (build / "run_report.md").read_text() == report, "the refusal wrote no report over the evidence"
