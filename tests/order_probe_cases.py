"""One case that test_order_leaks.py runs in a subprocess, after another test: not collected by the suite itself
(the name does not start with test_). It says whether the module state that tests set is back to what a fresh
process has (P1-21)."""
import assembly
import ledger
import run_report


def test_module_state_is_the_start_state():
    assert (ledger._film, ledger._run, run_report._current, assembly.level_observer) == (None, None, None, None)
