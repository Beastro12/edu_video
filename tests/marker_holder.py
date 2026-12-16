"""A process that holds a run marker, for tests/pilot_world.py's MarkerProcess (P3-7). Not a test.

    python tests/marker_holder.py WORK RUN_ID [--child]

Writes build/<slug>/running/<RUN_ID>.json with the same code a pipeline run uses, says `ready <pid of the
child or 0>`, and waits on stdin. With --child it first starts a real child that sleeps, with
close_fds=False: the way most likely to hand the marker's lock to a child. Only a descriptor that is not
inheritable stays out of it, so the child must not keep the lock when this process is killed."""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run_report  # noqa: E402

work, run_id, *flags = sys.argv[1:]
fd = run_report.mark_running(Path(work), run_id)
child = subprocess.Popen(["sleep", "120"], close_fds=False) if "--child" in flags else None
print("ready", child.pid if child else 0, flush=True)
sys.stdin.read()
