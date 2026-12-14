#!/usr/bin/env python3
"""Prepare and exercise the P4 Service Discovery scenario (B4) on one Docker host.

Web SSR resolves the private Gateway group through Consul. The lab withdraws and inscribes
instances while the same SSR processes keep running, degrades the registry, checks identities and
credentials, and repeats the B3 Cold Spare to prove that the reserve discovers the Gateways too.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import http.cookiejar
import importlib.util
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "p4-b3"))
import controller as b3  # noqa: E402  B3 owns the reserve activation and the supervised return.

ROOT = b3.ROOT
OUT = ROOT / "test-results" / "p4-b4"
LABS = Path(tempfile.gettempdir()).resolve() / f"vaulttv-p4-b4-{os.getuid()}"
FIXTURE = "b4fixture"
SEARCH = f"/search?q={FIXTURE}"
KNOWN = f"/channels/{FIXTURE}".encode()
GATEWAYS = ("gateway", "gateway-2")
TARGET = "gateway-2"
WITHDRAW_BUDGET = 15.0
ADMIT_BUDGET = 15.0
PARAMETERS = {"consul_check_interval_s": 3, "consul_check_timeout_s": 2, "registrar_reconcile_s": 2,
              "ssr_refresh_ms": 2000, "ssr_max_stale_ms": 15000, "ssr_registry_timeout_ms": 1500}


def save(path, record):
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="milliseconds")


def epoch(value):
    """RFC 3339 with up to nanoseconds, as written by Docker, Go and Node."""
    match = re.fullmatch(r"(.+?)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)", value)
    if not match:
        raise ValueError(value)
    head, fraction, zone = match.groups()
    zone = "+00:00" if zone == "Z" else zone
    return datetime.fromisoformat(f"{head}.{(fraction or '0')[:6].ljust(6, '0')}{zone}").timestamp()


def ms(later, earlier):
    return None if later is None or earlier is None else round((later - earlier) * 1000)


def wait_for(probe, timeout, message, interval=0.25):
    deadline = time.time() + timeout
    while True:
        value = probe()
        if value:
            return value
        if time.time() > deadline:
            raise AssertionError(message)
        time.sleep(interval)


def available_port(exclude=()):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = str(listener.getsockname()[1])
    # Another call can be handed the port this one just released: never return an excluded one.
    return port if port not in exclude else available_port(exclude)


class Project(b3.Project):
    """B3 project interface on a B4-owned path, plus the registrar's desired-state directory."""

    def __init__(self, path):
        self.path = Path(path).resolve()
        self.name = self.path.name
        if self.path.parent != LABS or not re.fullmatch(r"p4-b4-[a-f0-9]{12}", self.name):
            raise ValueError("Expected an owned B4 project under the private lab directory")
        self.state = self.path / "state"
        owner = json.loads((self.state / "owner.json").read_text())
        if owner != {"project": self.name, "root": str(ROOT)}:
            raise ValueError("B4 state belongs to another project")
        self.command = ("docker", "compose", "-p", self.name, "-f", str(self.path / "compose.json"))
        self.selection = self.state / "ssr-failover"
        self.targets = self.state / "discovery-targets"

    def inscribe(self, instance, present):
        file = self.targets / instance
        if present:
            with tempfile.NamedTemporaryFile(dir=self.targets, prefix=".target-", delete=False) as handle:
                handle.write(b"inscribed\n")
                temporary = Path(handle.name)
            temporary.chmod(0o644)
            temporary.replace(file)
        else:
            file.unlink(missing_ok=True)

    def finished_at(self, service):
        container = self.compose("ps", "-aq", service).decode().strip()
        state = json.loads(subprocess.check_output(["docker", "inspect", container]))[0]["State"]
        return epoch(state["FinishedAt"])

    def ssr_identity(self):
        container = self.compose("ps", "-q", "web").decode().strip()
        details = json.loads(subprocess.check_output(["docker", "inspect", container]))[0]
        assert details["State"]["Running"], "Primary SSR must remain running during discovery"
        return {"container_id": details["Id"], "started_at": details["State"]["StartedAt"],
                "restart_count": details["RestartCount"]}

    def json_logs(self, service, since, reserve=False):
        raw = self.compose("logs", "--no-log-prefix", "--since", iso(since - 1), service, timeout=60,
                           reserve=reserve).decode(errors="replace")
        for line in raw.splitlines():
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if isinstance(entry, dict) and isinstance(entry.get("time"), str):
                entry["t"] = epoch(entry["time"])
                if entry["t"] >= since:
                    yield entry


def ssr(project, since, service="web"):
    reserve = service == "web-spare"
    entries = list(project.json_logs(service, since, reserve=reserve))
    reads = [e for e in entries if e.get("event") == "gateway_read"]
    views = [e for e in entries if e.get("event") == "gateway_discovery"]
    return reads, views


def gateway_requests(project, since):
    result = []
    for service in GATEWAYS:
        for entry in project.json_logs(service, since):
            if entry.get("msg") == "request" and entry.get("event") == "gateway_request":
                result.append({k: entry[k] for k in ("t", "instance", "origin", "route", "ssrTarget", "requestId")
                               if k in entry})
    return result


def prepare(path):
    # The browser and mobile entries (ADR-040) each publish their own loopback port. The mobile one must not
    # keep its default (3446): it would collide with a running Vault TV or with another laboratory.
    web_port = available_port()
    os.environ.update(P1_PROFILE="local", P1_HTTPS_PORT=web_port, P1_MOBILE_HTTPS_PORT=available_port((web_port,)),
                      LOCAL_HTTPS_BIND="127.0.0.1")
    for key in ("LOCAL_PUBLIC_HOST", "LOCAL_SUBNET", "LOCAL_PROXY_IP", "GATEWAY_WEB_URL", "COMPOSE_PROFILES"):
        os.environ.pop(key, None)
    spec = importlib.util.spec_from_file_location("manage", ROOT / "infra/p1/manage.py")
    manage = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(manage)
    manage.HERE, manage.STATE, manage.PROJECT = path, path / "state", path.name
    env = manage.initialize()
    for relative in ("infra/broker/bootstrap.py", "infra/local/recovery_config.py",
                     "infra/local/notifications_config.py", "infra/local/vod_config.py",
                     "infra/local/chat_config.py", "infra/local/audit_config.py",
                     "infra/local/catalog_cache_config.py", "infra/local/discovery_config.py"):
        env = runpy.run_path(str(ROOT / relative))["initialize"](env, manage.STATE, manage.run)
    env.update(CATALOG_CACHE_ENABLED="true", CATALOG_METRICS_ENABLED="true")
    certificate = runpy.run_path(str(ROOT / "infra/local/notifications_config.py"))["certificate"]
    certificate(manage.STATE, manage.run, "web-spare", ())
    selection = manage.STATE / "ssr-failover"
    selection.mkdir(mode=0o755)
    active = selection / "active"
    active.write_text("primary\n", encoding="ascii")
    active.chmod(0o644)

    manifest = ("compose.yaml", "infra/broker/compose.yaml", "infra/audit/compose.yaml",
                "infra/local/compose.ssr-cold-spare.yaml", "infra/local/compose.service-discovery.yaml")
    cmd = ["docker", "compose", "--project-directory", str(ROOT), "--env-file", str(manage.STATE / "environment.env"),
           "-p", path.name, "--profile", "cold-spare", "--profile", "tools"]
    for file in manifest:
        cmd.extend(("-f", str(ROOT / file)))
    model = json.loads(manage.run([*cmd, "config", "--format", "json"], env=env, cwd=ROOT))
    runpy.run_path(str(ROOT / "infra/local/network_policy.py"))["validate"](model)
    services = model["services"]
    for name in ("consul", "discovery-provision", "discovery-registrar", "web-spare", "catalog-cache"):
        assert not services[name].get("ports"), f"{name} port published"
    for name in ("web", "web-spare"):
        environment = services[name]["environment"]
        assert environment["WEB_GATEWAY_UPSTREAM"] == "" and environment["WEB_GATEWAY_DISCOVERY_URL"]
    images = {service["image"]: path.name + "-" + name for name, service in services.items()
              if "build" in service and "image" in service}
    pull = []
    for name, service in services.items():
        original = service.get("image")
        if original in images:
            service["image"] = images[original]
        elif "build" in service:
            service["image"] = path.name + "-" + name
        else:
            pull.append(name)
        for port in service.get("ports", []):
            port["host_ip"] = "127.0.0.1"
            if name != "waf":
                port.pop("published", None)
    model["name"] = path.name
    config = path / "compose.json"
    config.touch(mode=0o600)
    save(config, model)
    return Project(path), env["WEB_ORIGIN"], pull, manage, env


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    """Non-hydrating HTTPS client: it only sees what SSR rendered."""

    def __init__(self, project, origin):
        self.origin = origin
        context = ssl.create_default_context(cafile=str(project.state / "ca.crt"))
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(),
                                                  urllib.request.HTTPSHandler(context=context),
                                                  urllib.request.HTTPCookieProcessor(self.cookies))

    def get(self, path, payload=None):
        headers = {"Accept": "text/html" if not path.startswith("/api/") else "application/json",
                   "X-Request-ID": "b4-" + uuid.uuid4().hex}
        data = None
        if payload is not None:
            status, _, csrf = self.get("/api/identity/csrf")
            assert status == 200, f"CSRF bootstrap returned {status}"
            challenge = json.loads(csrf)
            data = json.dumps(payload).encode()
            headers.update({"Content-Type": "application/json", "Origin": self.origin,
                            "X-XSRF-TOKEN": challenge["token"], "Idempotency-Key": str(uuid.uuid4())})
        request = urllib.request.Request(self.origin + path, data=data, headers=headers)
        try:
            reply = self.opener.open(request, timeout=2.5)
        except urllib.error.HTTPError as error:
            reply = error
        except (urllib.error.URLError, TimeoutError, OSError):
            return 0, {}, b""
        with reply:
            return reply.status, reply.headers, reply.read(4 * 1024 * 1024)

    def login(self):
        password = "Fixture-B4-" + uuid.uuid4().hex + "!aZ0"
        registration = {"handle": FIXTURE, "email": FIXTURE + "@example.test", "password": password}
        assert self.get("/api/identity/registrations", registration)[0] == 201, "Fixture registration"
        assert self.get("/api/identity/sessions", {"login": FIXTURE, "password": password})[0] == 200, "Fixture login"
        assert any(c.name == "stream_session" and c.secure for c in self.cookies), "Secure session cookie"

    def page(self, path, marker):
        start = time.time()
        status, headers, body = self.get(path)
        return {"path": path, "t": start, "ms": round((time.time() - start) * 1000), "status": status,
                "complete": status == 200 and marker in body, "requestId": headers.get("X-Request-ID")}

    def full_explore(self):
        status, _, body = self.get("/api/screens/explore")
        return status == 200 and json.loads(body)["meta"]["partial"] is False


class Sampler(threading.Thread):
    """Continuous anonymous requests of a page whose known result only exists if SSR got the aggregate."""

    def __init__(self, project, origin):
        super().__init__(daemon=True)
        self.client = Client(project, origin)
        self.samples, self.lock, self.halt = [], threading.Lock(), threading.Event()

    def run(self):
        while not self.halt.is_set():
            sample = self.client.page(SEARCH, KNOWN)
            with self.lock:
                self.samples.append(sample)
            self.halt.wait(0.2)

    def window(self, start, end=None):
        end = end or time.time()
        with self.lock:
            return [s for s in self.samples if start <= s["t"] < end]


class RegistryWatch:
    """Health of the Gateway group as seen by Consul, timestamped on arrival (blocking queries)."""

    def __init__(self, project):
        self.events, self.lock = [], threading.Lock()
        self.process = subprocess.Popen([*project.command, "exec", "-T", "discovery-registrar", "sh",
                                         "/opt/discovery/watch.sh"], stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, text=True, bufsize=1)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        for line in self.process.stdout:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            view = None
            if record.get("status") == "ok":
                view = {item["instance"]: item["status"] for item in record.get("instances", [])}
            with self.lock:
                self.events.append((time.time(), view))

    def first(self, after, predicate, timeout, message):
        def probe():
            with self.lock:
                return next((t for t, view in self.events if t >= after and view is not None and predicate(view)), None)
        return wait_for(probe, timeout, message)

    def history(self, start, end=None):
        end = end or time.time()
        with self.lock:
            return [{"ms": ms(t, start), "instances": view} for t, view in self.events if start <= t <= end]

    def close(self):
        self.process.terminate()


def selected_at(read):
    """SSR logs a read when it ends; the destination was chosen `ms` earlier."""
    return read["t"] - read.get("ms", 0) / 1000


def first_event(views, after, predicate):
    return next((v["t"] for v in views if v["t"] >= after and predicate(v)), None)


def reads_summary(reads, start):
    summary = {}
    for read in reads:
        key = f"{read.get('target')}:{read.get('status')}"
        summary[key] = summary.get(key, 0) + 1
    transient = [{"selected_ms": ms(selected_at(r), start), "ended_ms": ms(r["t"], start),
                  "target": r.get("target"), "status": r.get("status"),
                  "state": r.get("state"), "requestId": r.get("requestId")} for r in reads if r.get("status") != 200]
    return summary, transient


def correlate(project, since, read):
    """The Gateway that served the SSR read logs the same requestId as an internal Explorar call."""
    entries = [e for e in gateway_requests(project, since) if e.get("requestId") == read["requestId"]]
    internal = [e for e in entries if e.get("route") == "explore" and e.get("origin") == "internal"]
    page = [e for e in entries if e.get("route") == "web" and e.get("origin") == "edge"]
    assert internal and internal[0]["instance"] == read["target"], f"Gateway log for SSR read {read['requestId']}"
    assert page, f"Edge page for {read['requestId']}"
    return {"requestId": read["requestId"], "ssrSelected": read["target"], "explore": internal[0]["instance"],
            "pageEntry": page[0]["instance"], "ssrTarget": page[0].get("ssrTarget")}


def baseline(project, since):
    def both():
        reads, views = ssr(project, since)
        good = [r for r in reads if r.get("status") == 200]
        return (reads, views) if {r["target"] for r in good} >= set(GATEWAYS) else None
    reads, _ = wait_for(both, 30, "SSR must read from both Gateways", interval=1)
    good = [r for r in reads if r.get("status") == 200]
    examples = [correlate(project, since, next(r for r in good if r["target"] == name)) for name in GATEWAYS]
    return {"reads": reads_summary(reads, since)[0], "attribution": examples}


def withdrawal(project, watch, sampler, kind):
    start = time.time()
    if kind == "stop":
        project.compose("stop", "--timeout", "1", TARGET)
        fault = project.finished_at(TARGET)
    else:
        project.inscribe(TARGET, False)
        fault = start
    consul = watch.first(start, lambda view: view.get(TARGET) != "passing", 30, f"Consul kept {TARGET} healthy")

    def withdrawn():
        _, views = ssr(project, start)
        return first_event(views, start, lambda v: v["state"] in {"available", "stale"}
                           and TARGET not in v["targets"] and v["targets"])
    removed = wait_for(withdrawn, 30, f"SSR kept selecting {TARGET}", interval=0.5)
    time.sleep(4)
    reads, views = ssr(project, start)
    chosen = [selected_at(r) for r in reads if r.get("target") == TARGET]
    late = [r for r in reads if r.get("target") == TARGET and selected_at(r) > removed]
    assert not late, f"SSR selected {TARGET} after its withdrawal"
    survivor = [r for r in reads if r.get("target") == "gateway" and r.get("status") == 200 and selected_at(r) > removed]
    assert survivor, "SSR must keep serving through the healthy Gateway"
    samples = sampler.window(start)
    summary, transient = reads_summary(reads, start)
    result = {"kind": kind, "fault_utc": iso(fault), "consul_unhealthy_ms": ms(consul, fault),
              "ssr_withdrawn_ms": ms(removed, fault), "last_selection_ms": ms(max(chosen), fault) if chosen else None,
              "within_budget": removed - fault <= WITHDRAW_BUDGET, "reads": summary, "transient_reads": transient,
              "pages": len(samples), "pages_without_aggregate": sum(1 for s in samples if s["status"] == 200 and not s["complete"]),
              "pages_failed": sum(1 for s in samples if s["status"] != 200),
              "survivor_example": correlate(project, start, survivor[0]),
              "consul": watch.history(start), "ssr_view": [{"ms": ms(v["t"], fault), "state": v["state"],
                                                             "targets": v["targets"], "reason": v.get("reason")} for v in views]}
    assert result["within_budget"], f"Withdrawal took {result['ssr_withdrawn_ms']} ms"
    return result


def admission(project, watch, sampler, kind):
    start = time.time()
    if kind == "restart":
        project.compose("start", TARGET, timeout=60)
    else:
        project.inscribe(TARGET, True)
    registered = watch.first(start, lambda view: TARGET in view, 30, f"{TARGET} was not inscribed")
    healthy = watch.first(start, lambda view: view.get(TARGET) == "passing", 30, f"{TARGET} never passed")

    def served():
        reads, _ = ssr(project, start)
        return next((r for r in reads if r.get("target") == TARGET and r.get("status") == 200), None)
    read = wait_for(served, 30, f"SSR never read from {TARGET}", interval=0.5)
    reads, views = ssr(project, start)
    added = first_event(views, start, lambda v: TARGET in v["targets"])
    samples = sampler.window(start)
    result = {"kind": kind, "requested_utc": iso(start), "consul_registered_ms": ms(registered, start),
              "consul_passing_ms": ms(healthy, start), "ssr_added_after_passing_ms": ms(added, healthy),
              "first_read_after_passing_ms": ms(read["t"], healthy),
              "within_budget": read["t"] - healthy <= ADMIT_BUDGET, "first_read": correlate(project, start, read),
              "reads": reads_summary(reads, start)[0], "pages": len(samples),
              "pages_without_aggregate": sum(1 for s in samples if s["status"] == 200 and not s["complete"]),
              "pages_failed": sum(1 for s in samples if s["status"] != 200), "consul": watch.history(start)}
    assert result["within_budget"], f"Admission took {result['first_read_after_passing_ms']} ms"
    return result


def cycle(project, watch, sampler, number):
    since = time.time()
    original = project.ssr_identity()
    result = {"round": number, "baseline": baseline(project, since)}
    for label, transition, kind in (("withdrawal", withdrawal, "stop"), ("rejoin", admission, "restart"),
                                    ("deregistration", withdrawal, "deregister"), ("inscription", admission, "inscribe")):
        before = project.ssr_identity()
        phase = transition(project, watch, sampler, kind)
        after = project.ssr_identity()
        assert before == after == original, f"Primary SSR changed during {label}"
        result[label] = {**phase, "ssr_identity": {"before": before, "after": after}}
    return result


def swap(project, name, source):
    """Disposable project only: replace a leaf certificate in place (same inode as the bind mount)."""
    saved = {ext: (project.state / f"{name}.{ext}").read_bytes() for ext in ("crt", "key")}
    for ext in ("crt", "key"):
        (project.state / f"{name}.{ext}").write_bytes((project.state / f"{source}.{ext}").read_bytes())
    return saved


def restore(project, name, saved):
    for ext, content in saved.items():
        (project.state / f"{name}.{ext}").write_bytes(content)


def recovered(project, sampler, start):
    def both():
        _, views = ssr(project, start)
        return first_event(views, start, lambda v: v["state"] == "available" and set(v["targets"]) == set(GATEWAYS))
    available = wait_for(both, 60, "SSR did not recover the Gateway list", interval=0.5)
    complete = wait_for(lambda: next((s["t"] for s in sampler.window(start) if s["complete"]), None), 30,
                        "No complete page after recovery")
    return available, complete


def registry_outage(project, sampler, kind):
    start = time.time()
    saved = None
    if kind == "stop":
        project.compose("stop", "--timeout", "1", "consul")
    else:
        saved = swap(project, "consul", "gateway-a1")
        project.compose("restart", "consul", timeout=60)

    expected = "expired" if kind == "stop" else "rejected"

    def terminal_view():
        _, views = ssr(project, start)
        return next((v for v in views if v["state"] == expected
                     and (kind == "stop" or v.get("reason") == "tls")), None)

    terminal = wait_for(terminal_view, 45, f"Registry failure never reached {expected}", interval=0.5)
    end_of_validity = terminal["t"]
    time.sleep(3)
    reads, views = ssr(project, start)
    stale = first_event(views, start, lambda v: v["state"] == "stale")
    reasons = sorted({v.get("reason") for v in views if v.get("reason")})
    after = [r for r in reads if selected_at(r) > end_of_validity]
    assert after and all(r.get("target") is None and r.get("status") == 503 for r in after), "Invalid list still used"
    served_stale = [r for r in reads if stale and stale <= selected_at(r) < end_of_validity and r.get("status") == 200]
    age = None
    if kind == "stop":
        age = ms(end_of_validity, epoch(terminal["verifiedAt"]))
        expiry = PARAMETERS["ssr_max_stale_ms"]
        assert expiry <= age <= expiry + PARAMETERS["ssr_refresh_ms"] + 1000, f"Unexpected expiry age: {age} ms"
        assert served_stale, "No successful reads using the valid list during registry outage"
    else:
        assert not terminal["targets"], "TLS rejection did not clear the list"
    restored = time.time()
    if kind == "stop":
        project.compose("start", "consul", timeout=60)
    else:
        restore(project, "consul", saved)
        project.compose("restart", "consul", timeout=60)
    available, complete = recovered(project, sampler, restored)
    samples = sampler.window(start, restored)
    return {"kind": kind, "stale_ms": ms(stale, start), "terminal_state": expected,
            "terminal_ms": ms(end_of_validity, start), "last_verified_age_ms": age,
            "reads_served_while_stale": len(served_stale), "reads_refused_after_expiry": len(after),
            "reasons": reasons, "pages_complete_before_expiry": sum(1 for s in samples if s["complete"] and s["t"] < end_of_validity),
            "pages_without_aggregate_after_expiry": sum(1 for s in samples if not s["complete"] and s["t"] >= end_of_validity),
            "recovered_ms": ms(available, restored), "first_complete_page_ms": ms(complete, restored),
            "ssr_view": [{"ms": ms(v["t"], start), "state": v["state"], "targets": v["targets"],
                          "reason": v.get("reason")} for v in views]}


def empty_answer(project, sampler):
    start = time.time()
    for name in GATEWAYS:
        project.inscribe(name, False)

    def empty():
        _, views = ssr(project, start)
        return first_event(views, start, lambda v: v["state"] == "empty")
    became_empty = wait_for(empty, 30, "Zero healthy instances not reported", interval=0.5)
    time.sleep(3)
    reads, views = ssr(project, start)
    after = [r for r in reads if selected_at(r) > became_empty]
    assert after and all(r.get("target") is None and r.get("state") == "empty" for r in after), "Previous list reused"
    restored = time.time()
    for name in GATEWAYS:
        project.inscribe(name, True)
    available, complete = recovered(project, sampler, restored)
    return {"empty_ms": ms(became_empty, start), "reads_refused": len(after),
            "pages_without_aggregate": sum(1 for s in sampler.window(became_empty, restored) if not s["complete"]),
            "recovered_ms": ms(available, restored), "first_complete_page_ms": ms(complete, restored),
            "ssr_view": [{"ms": ms(v["t"], start), "state": v["state"], "targets": v["targets"]} for v in views]}


def wrong_gateway_identity(project, watch, sampler):
    start = time.time()
    saved = swap(project, "gateway-a2", "gateway-a1")  # valid for "gateway", not for "gateway-2"
    try:
        project.compose("restart", TARGET, timeout=60)
        restarted = time.time()
        time.sleep(10)
        with watch.lock:
            latest = next((view for _, view in reversed(watch.events) if view is not None), {})
        assert latest.get(TARGET) != "passing", "Consul accepted a certificate for another name"
        reads, _ = ssr(project, restarted + 4)
        assert not [r for r in reads if r.get("target") == TARGET and r.get("status") == 200], "SSR used the wrong identity"
        consul_status = latest.get(TARGET)
    finally:
        restore(project, "gateway-a2", saved)
        project.compose("restart", TARGET, timeout=60)
    healthy = watch.first(time.time(), lambda view: view.get(TARGET) == "passing", 30, f"{TARGET} did not recover")
    return {"consul_status_with_wrong_name": consul_status, "ssr_reads_to_wrong_identity": 0,
            "consul": watch.history(start), "recovered_after_restore_ms": ms(healthy, start)}


NODE_SCOPE = """
const read = (await import('node:fs')).readFileSync;
const token = read('/run/secrets/consul-ssr.token', 'utf8').trim();
const api = 'https://consul:8501';
const h = { 'X-Consul-Token': token };
const register = await fetch(api + '/v1/agent/service/register', { method: 'PUT', headers: h,
  body: JSON.stringify({ ID: 'b4-forbidden', Name: 'gateway-api', Address: 'gateway', Port: 8097 }) });
const own = await fetch(api + '/v1/health/service/gateway-api?passing=true', { headers: h });
const other = await fetch(api + '/v1/health/service/consul', { headers: h });
const invalid = await fetch(api + '/v1/health/service/gateway-api',
  { headers: { 'X-Consul-Token': '00000000-0000-4000-8000-000000000000' } });
const anonymous = await fetch(api + '/v1/health/service/gateway-api');
const plain = await fetch('http://consul:8500/v1/status/leader').then((r) => r.status, () => 'refused');
console.log(JSON.stringify({ register: register.status, own: { status: own.status, entries: (await own.json()).length },
  otherService: { status: other.status, filtered: other.headers.get('x-consul-results-filtered-by-acls'),
    entries: (await other.json()).length },
  invalidToken: invalid.status, anonymous: { status: anonymous.status, entries: (await anonymous.json()).length },
  plainHttp: plain }));
"""


def credentials(project):
    ssr_scope = json.loads(project.compose("exec", "-T", "web", "node", "--input-type=module", "-e", NODE_SCOPE,
                                           timeout=30).decode().strip().splitlines()[-1])
    assert ssr_scope["register"] == 403 and ssr_scope["own"]["entries"] == 2
    assert ssr_scope["otherService"]["entries"] == 0 and ssr_scope["invalidToken"] == 403
    assert ssr_scope["anonymous"]["entries"] == 0 and ssr_scope["plainHttp"] == "refused"
    probe = ("printf 'X-Consul-Token: %s\\n' \"$(cat /run/secrets/consul-registrar.token)\" > /tmp/h; "
             "curl -s -o /dev/null -w '%{http_code}' --cacert /run/secrets/ca.crt -H @/tmp/h -X PUT "
             "--data '{\"ID\":\"b4-core\",\"Name\":\"core\",\"Address\":\"core\",\"Port\":8081}' "
             "https://consul:8501/v1/agent/service/register; rm -f /tmp/h")
    registrar_other = project.compose("exec", "-T", "discovery-registrar", "sh", "-c", probe, timeout=30).decode()
    assert registrar_other.strip() == "403", "Registrar wrote outside the Gateway group"
    return {"ssr_token": ssr_scope, "registrar_register_other_service": int(registrar_other)}


def reserve(project, client, sampler):
    t = time.monotonic()
    events = []

    def event(name):
        events.append({"event": name, "ms": round((time.monotonic() - t) * 1000)})

    def sample():
        pages = (client.page(SEARCH, KNOWN), client.page("/profile", FIXTURE.encode()))
        return {"search": pages[0], "profile": pages[1], "ok": all(p["complete"] for p in pages)}

    start = time.time()
    state = project.compose("ps", "--all", "--format", "json", "web-spare", reserve=True).splitlines()
    assert json.loads(state[0])["State"] in {"created", "exited"}, "Reserve must start stopped"
    baseline = sample()
    assert baseline["ok"], "Primary SSR with session and discovery"
    stop, samples = threading.Event(), []
    with ThreadPoolExecutor(max_workers=2) as workers:
        monitors = [workers.submit(b3.watch, project, event, stop) for _ in range(2)]
        try:
            event("primary_stop_requested")
            project.compose("stop", "--timeout", "1", "web")
            while time.monotonic() - t < 67:
                samples.append(sample())
                if (len(samples) >= 3 and not all(s["ok"] for s in samples) and all(s["ok"] for s in samples[-2:])
                        and project.selected() == "spare"):
                    break
                time.sleep(0.4)
            else:
                raise RuntimeError("SSR did not recover through the reserve")
        finally:
            stop.set()
        outcomes = [future.result() for future in monitors]
    assert outcomes.count("switched") == 1, outcomes
    first_failure = min(s[n]["t"] for s in samples for n in ("search", "profile") if not s[n]["complete"])
    recovery = max(samples[-2][n]["t"] + samples[-2][n]["ms"] / 1000 for n in ("search", "profile"))
    extra = [client.page(SEARCH, KNOWN) for _ in range(8)]
    time.sleep(1)
    reads, views = ssr(project, start, "web-spare")
    served = {r["target"] for r in reads if r.get("status") == 200}
    assert served == set(GATEWAYS), f"The reserve must discover both Gateways: {served}"
    spare_reads = [r for r in reads if r.get("status") == 200 and r.get("requestId") in
                   {s["requestId"] for s in extra if s["complete"]}]
    attribution = [correlate(project, start, read) for read in spare_reads[:2]]
    assert all(entry["ssrTarget"] == "spare" for entry in attribution), "Pages must come from the reserve"

    def verify_primary():
        check = sample()
        return check["ok"]

    b3.failback(project, verify_primary, event)
    after = time.time()
    time.sleep(2)
    final = sample()
    primary_reads, _ = ssr(project, after)
    assert final["ok"] and any(r.get("status") == 200 for r in primary_reads), "Primary SSR after the return"
    return {"recovery_ms": round((recovery - first_failure) * 1000), "monitor_outcomes": outcomes, "events": events,
            "failed_pages": sum(not s[n]["complete"] for s in samples for n in ("search", "profile")),
            "session_kept": samples[-1]["profile"]["complete"], "reserve_targets": sorted(served),
            "reserve_view": [{"ms": ms(v["t"], start), "state": v["state"], "targets": v["targets"]} for v in views],
            "reserve_attribution": attribution, "failback_verified": True}


def controls(project, client):
    status, headers, _ = client.get("/")
    assert status == 200 and headers.get("Strict-Transport-Security"), "HSTS"
    try:
        urllib.request.build_opener(urllib.request.ProxyHandler({})).open(client.origin + "/", timeout=4).close()
    except urllib.error.URLError as error:
        assert isinstance(error.reason, ssl.SSLCertVerificationError)
    else:
        raise AssertionError("The client trusted the disposable CA without configuration")
    published = {}
    for service in ("consul", "discovery-registrar", "gateway", "gateway-2"):
        report = json.loads(project.compose("ps", "--format", "json", service).splitlines()[0])
        published[service] = [p for p in report.get("Publishers") or [] if p.get("PublishedPort")]
        assert not published[service], f"{service} publishes a port"
    container = project.compose("ps", "-q", "consul").decode().strip()
    networks = json.loads(subprocess.check_output(["docker", "inspect", container]))[0]["NetworkSettings"]["Networks"]
    assert set(networks) == {f"{project.name}_discovery"}, f"Consul networks: {sorted(networks)}"
    with socket.socket() as probe:
        probe.settimeout(1)
        host_api = probe.connect_ex(("127.0.0.1", 8501))
    assert host_api != 0, "The registry API answers on the host"
    return {"hsts": True, "untrusted_ca_rejected": True, "published_ports": published,
            "consul_networks": sorted(networks), "host_tcp_8501_open": host_api == 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="Keep only this lab's Compose project for diagnosis")
    parser.add_argument("--prepare-only", action="store_true", help="Resolve and build the isolated profile without starting it")
    parser.add_argument("--rounds", type=int, default=3, choices=range(1, 6))
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    LABS.mkdir(mode=0o700, exist_ok=True)
    path = LABS / ("p4-b4-" + uuid.uuid4().hex[:12])
    path.mkdir(mode=0o700)
    report_dir = OUT / path.name
    report_dir.mkdir(mode=0o700)
    print(f"Proyecto de ensayo {path.name} · estado privado en {path}", flush=True)
    git = ["git"]
    probe = subprocess.run([*git, "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    if probe.returncode and shutil.which("git.exe"):
        git = ["git.exe"]
        probe = subprocess.run([*git, "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    probe.check_returncode()
    revision = probe.stdout.strip()
    dirty = bool(subprocess.check_output([*git, "status", "--porcelain"], cwd=ROOT, text=True).strip())
    project, origin, pull, manage, env = prepare(path)
    watch = sampler = None
    try:
        print("Preparando imágenes y dependencias fijadas por el repositorio", flush=True)
        project.compose("pull", "--policy", "missing", *pull, timeout=900, reserve=True)
        project.compose("--profile", "tools", "build", "--quiet", timeout=2400, reserve=True)
        if args.prepare_only:
            return
        print("Arrancando el despliegue aislado", flush=True)
        project.compose("up", "-d", "--wait", "--wait-timeout", "180",
                        "broker-1", "broker-2", "broker-3", timeout=240)
        manage.reconcile_broker_cluster(env)
        project.compose("up", "-d", "--wait", "--wait-timeout", "240", timeout=320)
        project.compose("create", "--no-build", "web-spare", reserve=True)
        client = Client(project, origin)
        deadline = time.monotonic() + 120
        while True:
            core_status = client.get("/api/identity/csrf")[0]
            if core_status == 200 and project.ready("primary") and project.renders("primary") and client.full_explore():
                break
            assert time.monotonic() < deadline, f"SSR or providers not ready (CSRF HTTP {core_status})"
            time.sleep(1)
        client.login()
        assert KNOWN in client.get(SEARCH)[2], "Known fixture in SSR search"
        watch = RegistryWatch(project)
        watch.first(0, lambda view: all(view.get(g) == "passing" for g in GATEWAYS), 30, "Both Gateways inscribed")
        sampler = Sampler(project, origin)
        sampler.start()
        details = []
        for number in range(1, args.rounds + 1):
            details.append(cycle(project, watch, sampler, number))
            save(report_dir / "partial.json", details)
            last = details[-1]
            print(f"Ronda {number}: baja {last['withdrawal']['ssr_withdrawn_ms']} ms · alta "
                  f"{last['inscription']['first_read_after_passing_ms']} ms tras salud", flush=True)
        degradation = {"registry_stopped": registry_outage(project, sampler, "stop"),
                       "registry_wrong_identity": registry_outage(project, sampler, "tls"),
                       "zero_healthy": empty_answer(project, sampler),
                       "gateway_wrong_identity": wrong_gateway_identity(project, watch, sampler),
                       "credentials": credentials(project)}
        save(report_dir / "partial.json", {"rounds": details, "degradation": degradation})
        print("Degradación y controles de identidad completados", flush=True)
        cold_spare = reserve(project, client, sampler)
        print(f"Reserva fría: recuperación en {cold_spare['recovery_ms']} ms", flush=True)
        checks = controls(project, client)
        report = {"sha": revision, "dirty": dirty, "utc": datetime.now(timezone.utc).isoformat(),
                  "topology": "single Docker host: 2 Gateways, primary SSR, stopped Cold Spare, 1 Consul server",
                  "ca_sha256": hashlib.sha256((project.state / "ca.crt").read_bytes()).hexdigest(),
                  "parameters": PARAMETERS, "rounds": details, "degradation": degradation,
                  "cold_spare": cold_spare, "controls": checks}
        save(report_dir / "evidence.json", report)
        print(f"Evidencia {report_dir / 'evidence.json'}", flush=True)
    finally:
        if sampler:
            sampler.halt.set()
        if watch:
            watch.close()
        if not args.keep:
            project.compose("down", "--volumes", "--remove-orphans", reserve=True, timeout=180)


if __name__ == "__main__":
    main()
