"""Host-side controller for the private destinations of the B3 experiment."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "test-results" / "p4-b3"
LABS = Path(tempfile.gettempdir()).resolve() / f"vaulttv-p4-b3-{os.getuid()}"
SERVICES = {"primary": "web", "spare": "web-spare"}
RECOVERY_BUDGET = 45.0
SAMPLE_INTERVAL = 1.0


class Project:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.name = self.path.name
        if self.path.parent != LABS.resolve() or not re.fullmatch(r"p4-b3-[a-f0-9]{12}", self.name):
            raise ValueError("Expected an owned B3 project under the private lab directory")
        self.state = self.path / "state"
        owner = json.loads((self.state / "owner.json").read_text())
        if owner != {"project": self.name, "root": str(ROOT)}:
            raise ValueError("B3 state belongs to another project")
        self.command = ("docker", "compose", "-p", self.name, "-f", str(self.path / "compose.json"))
        self.selection = self.state / "ssr-failover"

    def compose(self, *args, timeout=15, reserve=False):
        profile = ("--profile", "cold-spare") if reserve else ()
        result = subprocess.run([*self.command, *profile, *args], cwd=ROOT, capture_output=True,
                                timeout=timeout)
        if result.returncode:
            with (self.path / "diagnostics.log").open("ab") as log:
                log.write(result.stdout + result.stderr)
            raise RuntimeError(f"Compose {args[0]} failed in {self.name}")
        return result.stdout

    def selected(self):
        try:
            with (self.selection / "active").open("rb") as file:
                value = file.read(9)
        except OSError:
            return "unavailable"
        for role in SERVICES:
            if value in (role.encode(), (role + "\n").encode()):
                return role
        return "unavailable"

    def select(self, role):
        if role not in SERVICES:
            raise ValueError("Invalid SSR role")
        with tempfile.NamedTemporaryFile(dir=self.selection, prefix=".active-", delete=False) as file:
            temporary = Path(file.name)
            file.write(f"{role}\n".encode())
        try:
            temporary.chmod(0o644)
            temporary.replace(self.selection / "active")
        finally:
            temporary.unlink(missing_ok=True)

    @contextmanager
    def operator(self):
        with (self.selection / "operator.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
            else:
                yield True

    def tls_probe(self, role, path, timeout=2.0):
        service = SERVICES[role]
        # SSR's private listener is on presentation, which Core cannot reach.
        # Use Node from the target container to probe its HTTPS listener by name.
        probe = r"""
const https = require('node:https');
const { readFileSync } = require('node:fs');
const [service, path] = process.argv.slice(1);
const ca = readFileSync('/run/secrets/ca.crt');
https.get({ hostname: service, port: 3443, path, ca }, (response) => {
  process.stdout.write(`${response.statusCode}\n`);
  response.on('error', () => { process.exitCode = 1; });
  response.pipe(process.stdout);
}).on('error', () => { process.exitCode = 1; });
"""
        command = [*self.command, "--profile", "cold-spare", "exec", "-T", service,
                   "node", "-e", probe, service, path]
        try:
            result = subprocess.run(command, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return 0, b""
        status, _, body = result.stdout.partition(b"\n")
        return (int(status), body) if result.returncode == 0 and status.isdigit() else (0, b"")

    def ready(self, role):
        return self.tls_probe(role, "/readyz", timeout=1.5)[0] == 204

    def renders(self, role):
        status, body = self.tls_probe(role, "/")
        # The VOD section renders real data or a confirmed empty result only when
        # the private Explorar call succeeds.
        return (status == 200 and b'id="root"' in body and b'id="vod-results"' in body
                and b"Cargando grabaciones" not in body and b"Reintentar grabaciones" not in body)


def ready_before(project, role, deadline):
    while time.monotonic() < deadline:
        if project.ready(role) and project.renders(role):
            return time.monotonic() <= deadline
        time.sleep(min(SAMPLE_INTERVAL, max(0, deadline - time.monotonic())))
    return False


def activate(project, event):
    with project.operator() as locked:
        if not locked:
            return "busy"
        if project.selected() == "spare":
            return "already_spare"
        if project.selected() != "primary":
            return "invalid_selection"
        event("detected")
        deadline = time.monotonic() + RECOVERY_BUDGET
        event("start_ordered")
        try:
            project.compose("start", SERVICES["spare"], reserve=True, timeout=RECOVERY_BUDGET)
            # Compose can report success for an empty start. Verify an actual process.
            if not project.compose("ps", "-q", "--status", "running", SERVICES["spare"], reserve=True).strip():
                event("start_failed")
                return "start_failed"
        except (RuntimeError, subprocess.TimeoutExpired):
            event("start_failed")
            return "start_failed"
        if not ready_before(project, "spare", deadline):
            event("reserve_not_ready")
            return "reserve_not_ready"
        event("reserve_ready")
        project.select("spare")
        event("switched")
        return "switched"


def watch(project, event, stop):
    failures = 0
    while not stop.is_set():
        current = project.selected()
        if current != "primary":
            return "already_spare" if current == "spare" else "invalid_selection"
        failures = 0 if project.ready("primary") else failures + 1
        if failures == 2:
            return activate(project, event)
        stop.wait(SAMPLE_INTERVAL)
    return "stopped"


def failback(project, check_public, event):
    with project.operator() as locked:
        if not locked or project.selected() != "spare":
            raise RuntimeError("Failback needs the active reserve and an exclusive operator")
        deadline = time.monotonic() + RECOVERY_BUDGET
        project.compose("start", SERVICES["primary"])
        if not ready_before(project, "primary", deadline):
            raise RuntimeError("Primary has not recovered")
        project.select("primary")
        try:
            valid = False
            while time.monotonic() < deadline:
                if check_public():
                    valid = True
                    break
                time.sleep(min(SAMPLE_INTERVAL, max(0, deadline - time.monotonic())))
            if not valid:
                raise RuntimeError("Public validation of the primary failed")
        except BaseException:
            project.select("spare")
            event("failback_reverted")
            raise
        event("returned_primary")
        project.compose("stop", "--timeout", "1", SERVICES["spare"], reserve=True)
        event("reserve_stopped")
