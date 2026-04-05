import ctypes
import os
import signal
import subprocess
import sys

child = None
PR_SET_CHILD_SUBREAPER = 36

try:
    libc = ctypes.CDLL(None)
    libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
except Exception:
    libc = None

def _reap_orphans():
    while True:
        try:
            pid, _status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid <= 0:
            return

def _terminate_child():
    global child
    if child is None or child.poll() is not None:
        _reap_orphans()
        return
    try:
        os.killpg(os.getpgid(child.pid), signal.SIGTERM)
        child.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        os.killpg(os.getpgid(child.pid), signal.SIGKILL)
        child.wait(timeout=1.0)
    except ProcessLookupError:
        pass
    _reap_orphans()

def _handle_signal(signum, frame):
    _terminate_child()
    sys.exit(143)

signal.signal(signal.SIGTERM, _handle_signal)
signal.signal(signal.SIGINT, _handle_signal)

child = subprocess.Popen(
    sys.argv[1:],
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    text=True,
    start_new_session=True,
)
stdout, stderr = child.communicate()
_reap_orphans()
sys.stdout.write(stdout)
sys.stderr.write(stderr)
sys.exit(child.returncode)
