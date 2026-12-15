"""Detached measurement jobs: a brief operator-PC network loss cannot kill k6."""
import json
import re
import time


def read(n, node, command, deadline=180):
    until = time.monotonic() + deadline
    while True:
        try:
            return n.ssh(node, command, timeout=20, label="read measurement state")
        except RuntimeError:
            if time.monotonic() >= until:
                raise
            time.sleep(3)


def start(n, node, directory, code):
    if not re.fullmatch(r"/opt/vault/perf/[a-zA-Z0-9_-]+", directory):
        raise ValueError("Invalid measurement directory")
    n.ssh(node, f"install -d -m 700 {directory}; cat > {directory}/job.py", stdin=code,
          label="upload detached measurement")
    # A UUID plus flock makes repeating the start after an uncertain SSH result safe.
    command = (f"test -f {directory}/result.json || "
               f"(nohup flock -n {directory}/job.lock python3 {directory}/job.py "
               f">{directory}/job.stdout 2>{directory}/job.stderr </dev/null &)")
    for attempt in range(3):
        try:
            n.ssh(node, command, timeout=20, label="start detached measurement")
            return
        except RuntimeError:
            if attempt == 2:
                raise
            time.sleep(3)


def result(n, node, directory, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        content = read(n, node, f"if test -f {directory}/result.json; then cat {directory}/result.json; fi")
        if content.strip():
            return json.loads(content)
        time.sleep(1)
    diagnostic = read(n, node, f"tail -c 1500 {directory}/job.stderr")
    raise RuntimeError("Measurement did not complete; retained on generator: " + directory + "\n" + diagnostic)
