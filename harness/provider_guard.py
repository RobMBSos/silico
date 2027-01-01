"""Keep a POSIX model tool inside the lifetime of the loop that approved it.

Silicø starts this process as a new session leader. It holds any worker
locks on behalf of the caller. The tool gets its own process group and the
original standard streams, but receives none of the locks.
"""

import os
import signal
import subprocess
import sys


def main(parent, command):
    group = os.getpid()
    if os.name != "posix" or os.getsid(0) != group or os.getpgrp() != group or os.getppid() != parent:
        return 1
    stopped = False

    def stop(signum, frame):
        nonlocal stopped
        stopped = True

    for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(signum, stop)
    if stopped or os.getppid() != parent:
        return 1
    process = subprocess.Popen(command, process_group=0, close_fds=True)
    try:
        while not stopped and os.getppid() == parent:
            try:
                return process.wait(timeout=0.1)
            except subprocess.TimeoutExpired:
                continue
        return 1
    finally:
        # Stop any helpers still in our tool's group, including after a
        # successful exit. Never signal a PID read from a file.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            # macOS can report EPERM when the only remaining group members
            # are exiting. Preserve the completed tool's status and reply.
            if process.poll() is None:
                raise
        process.wait()


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]), sys.argv[2:]))
