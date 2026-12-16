"""P1-17, P1-21: a test leaves no module state behind for the next one. `make check` runs files in alphabetical
order, which hid two leaks (found in the P3-9 and P3-8 reviews). Each pair here runs in a fresh process, in both
orders, because the order is the point."""
import subprocess
import sys

import pytest
from conftest import ROOT

QA = "tests/test_qa.py::test_healthy_film_passes_and_writes_qa_json"
FORMAT = "tests/test_assembly.py::test_scene_format_is_normalised"
A_ENDS_FIRST = "tests/test_run_report.py::test_two_runs_of_one_build_each_keep_their_own_marker_until_they_end[A ends first]"
LOGGED_COST = "tests/test_budget.py::test_every_paid_call_is_logged_with_its_estimated_cost"
PROBE = "tests/order_probe_cases.py::test_module_state_is_the_start_state"

PAIRS = {
    "qa leaves W/H (P1-17)": (QA, FORMAT),
    "out-of-order recordings leave a film in the ledger (P1-21)": (A_ENDS_FIRST, LOGGED_COST),
    "out-of-order recordings leave module state set (E2)": (A_ENDS_FIRST, PROBE),
}


def run_in_order(first: str, second: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "pytest", first, second, "-q", "-p", "no:cacheprovider", "--no-header",
                           "-p", "no:randomly"], capture_output=True, text=True, timeout=240, cwd=ROOT)


@pytest.mark.parametrize("reverse", [False, True], ids=["in this order", "in the reverse order"])
@pytest.mark.parametrize("pair", PAIRS, ids=list(PAIRS))
def test_a_pair_of_tests_passes_in_either_order(pair, reverse):
    first, second = PAIRS[pair][::-1] if reverse else PAIRS[pair]
    done = run_in_order(first, second)
    assert done.returncode == 0 and "2 passed" in done.stdout, f"{first} then {second}:\n{done.stdout[-1500:]}"
