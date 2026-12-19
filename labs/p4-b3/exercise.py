#!/usr/bin/env python3
"""Prepare and exercise the full P4 Cold Spare scenario on one Docker host."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import http.cookiejar
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import runpy
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid

from controller import LABS, OUT, ROOT, Project, activate, failback, watch


def save(path, record):
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def available_port(exclude=()):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = str(listener.getsockname()[1])
    # Another call can be handed the port this one just released: never return an excluded one.
    return port if port not in exclude else available_port(exclude)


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
                     "infra/local/catalog_cache_config.py"):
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
                "infra/local/compose.ssr-cold-spare.yaml")
    cmd = ["docker", "compose", "--project-directory", str(ROOT), "--env-file", str(manage.STATE / "environment.env"),
           "-p", path.name, "--profile", "cold-spare", "--profile", "tools"]
    for file in manifest:
        cmd.extend(("-f", str(ROOT / file)))
    model = json.loads(manage.run([*cmd, "config", "--format", "json"], env=env, cwd=ROOT))
    policy = runpy.run_path(str(ROOT / "infra/local/network_policy.py"))
    policy["validate"](model)
    services = model["services"]
    assert "cold-spare" in services["web-spare"]["profiles"]
    assert not services["web-spare"].get("ports")
    assert services["core"]["environment"]["CATALOG_CACHE_ENABLED"] == "true"
    assert not services["catalog-cache"].get("ports"), "Catalog cache port published"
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
    assert services["web-spare"]["image"] == services["web"]["image"]
    model["name"] = path.name
    config = path / "compose.json"
    config.touch(mode=0o600)
    save(config, model)
    return Project(path), env["WEB_ORIGIN"], pull, manage, env


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    def __init__(self, project, origin):
        self.origin = origin
        context = ssl.create_default_context(cafile=str(project.state / "ca.crt"))
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(),
                                                  urllib.request.HTTPSHandler(context=context),
                                                  urllib.request.HTTPCookieProcessor(self.cookies))

    def get(self, path, payload=None):
        headers = {"Accept": "text/html" if not path.startswith("/api/") else "application/json",
                   "X-Request-ID": "b3-" + uuid.uuid4().hex}
        data = None
        if payload is not None:
            status, _, csrf = self.get("/api/identity/csrf")
            assert status == 200, f"CSRF bootstrap returned {status}"
            challenge = json.loads(csrf)
            assert challenge["headerName"] == "X-XSRF-TOKEN"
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
        self.handle = "b3fixture"
        password = "Fixture-B3-" + uuid.uuid4().hex + "!aZ0"
        registration = {"handle": self.handle, "email": self.handle + "@example.test", "password": password}
        registered = self.get("/api/identity/registrations", registration)[0]
        assert registered == 201, f"Fixture registration returned {registered}"
        assert self.get("/profile")[0] == 302, "Anonymous profile must redirect"
        login = self.get("/api/identity/sessions", {"login": self.handle, "password": password})[0]
        assert login == 200, f"Fixture login returned {login}"
        assert any(cookie.name == "stream_session" and cookie.secure for cookie in self.cookies), "Secure session cookie"

    def full_explore(self):
        status, _, body = self.get("/api/screens/explore")
        if status != 200:
            return False
        screen = json.loads(body)
        return screen["meta"]["partial"] is False and all(key in screen for key in ("discovery", "vods"))

    def sample(self, start):
        responses = {}
        for path, name, marker in (("/", "home", b"No encontramos grabaciones"),
                                   ("/profile", "profile", self.handle.encode()),
                                   ("/api/taxonomy", "catalog", b'"catalogVersion"')):
            status, headers, body = self.get(path)
            ok = status == 200 and marker in body
            if name == "profile":
                ok = ok and b"Personaliza tu perfil" in body and "no-store" in headers.get("Cache-Control", "")
            response = {"status": status, "ok": ok, "requestId": headers.get("X-Request-ID"),
                        "ms": round((time.monotonic() - start) * 1000)}
            if name == "catalog" and ok:
                catalog = json.loads(body)
                assert set(catalog) == {"catalogVersion", "categories", "tags"}, "Catalog contract"
                assert type(catalog["catalogVersion"]) is int and catalog["categories"] and catalog["tags"], "Catalog fixture"
                response["sha256"] = hashlib.sha256(json.dumps(catalog, sort_keys=True).encode()).hexdigest()
            responses[name] = response
        return responses


def logs(project):
    result = []
    for line in project.compose("logs", "--no-log-prefix", "gateway", "gateway-2", timeout=45).splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("event") == "gateway_request":
            result.append({k: entry[k] for k in ("instance", "origin", "route", "ssrTarget", "requestId") if k in entry})
    return result


def correct(sample):
    return sample["home"]["ok"] and sample["profile"]["ok"]


def proof(project, sample, target):
    relevant = {r["requestId"] for r in (sample["home"], sample["profile"])}
    lines = [entry for entry in logs(project) if entry.get("requestId") in relevant]
    web = [entry for entry in lines if entry.get("ssrTarget") == target and entry.get("route") == "web"
           and entry.get("origin") == "edge"]
    assert {entry["requestId"] for entry in web} == relevant, f"Both pages must be attributed to {target}"
    assert any(entry.get("route") == "explore" and entry.get("requestId") == sample["home"]["requestId"]
               and entry.get("origin") == "internal" for entry in lines), "SSR aggregate correlation"
    assert any(entry.get("route") == "core" and entry.get("requestId") == sample["profile"]["requestId"]
               and entry.get("origin") == "internal" for entry in lines), "SSR session correlation"
    return lines


def instance_ids(project):
    return {name: project.compose("ps", "-q", name).decode().strip() for name in ("gateway", "gateway-2")}


def standby_status(project):
    raw = project.compose("ps", "--all", "--format", "json", "web-spare", reserve=True).splitlines()
    reports = [json.loads(line) for line in raw]
    assert len(reports) == 1
    assert not any(port.get("PublishedPort") for port in reports[0].get("Publishers") or []), "Reserve port published"
    return reports[0]["State"]


def cycle(project, client, repeat):
    t = time.monotonic()
    events = []

    def event(name):
        events.append({"event": name, "ms": round((time.monotonic() - t) * 1000)})

    standby = standby_status(project)
    assert standby in {"created", "exited"} and project.ready("primary")
    gateways = instance_ids(project)
    baseline = client.sample(t)
    assert correct(baseline) and baseline["catalog"]["ok"], "Primary baseline"
    primary = proof(project, baseline, "primary")
    event("primary_stop_requested")
    stop = threading.Event()
    samples = []
    with ThreadPoolExecutor(max_workers=2) as workers:
        monitors = [workers.submit(watch, project, event, stop) for _ in range(2)]
        try:
            project.compose("stop", "--timeout", "1", "web")
            while time.monotonic() - t < 67:
                samples.append(client.sample(t))
                if (len(samples) >= 3 and not all(correct(s) for s in samples)
                        and all(correct(s) for s in samples[-2:]) and project.selected() == "spare"):
                    break
                time.sleep(0.4)
            else:
                raise RuntimeError("SSR did not recover with two valid public samples")
        finally:
            stop.set()
        outcomes = [future.result() for future in monitors]
    assert outcomes.count("switched") == 1 and [x["event"] for x in events].count("start_ordered") == 1
    first_failure = min(s[name]["ms"] for s in samples for name in ("home", "profile") if not s[name]["ok"])
    first_recovery = max(samples[-2][name]["ms"] for name in ("home", "profile"))
    assert first_recovery - first_failure <= 60000, "Recovery exceeded 60 s"
    catalog_sha256 = baseline["catalog"]["sha256"]
    assert all(s["catalog"].get("sha256") == catalog_sha256 for s in samples), "Catalog changed during SSR recovery"
    recovered = [*proof(project, samples[-2], "spare"), *proof(project, samples[-1], "spare")]
    assert client.full_explore(), "Explore must remain a complete screen after recovery"

    def verify_primary():
        check = client.sample(t)
        if not correct(check) or check["catalog"].get("sha256") != catalog_sha256:
            return False
        proof(project, check, "primary")
        return True

    failback(project, verify_primary, event)
    assert standby_status(project) == "exited" and instance_ids(project) == gateways, "Failback or Gateway restart"
    return {"round": repeat, "standby_before": standby, "first_failure_ms": first_failure,
            "last_primary_success_ms": max(baseline[name]["ms"] for name in ("home", "profile")),
            "first_complete_spare_success_ms": first_recovery, "recovery_ms": first_recovery - first_failure,
            "failed_pages": sum(not s[name]["ok"] for s in samples for name in ("home", "profile")),
            "monitor_outcomes": outcomes, "events": events, "samples": samples,
            "attribution": primary + recovered, "failback_verified": True, "gateways_unchanged": True,
            "catalog_sha256": catalog_sha256}


def controls(project, client):
    selector = project.selection / "active"
    selector.write_text("unknown\n", encoding="ascii")
    try:
        assert client.get("/")[0] == 503 and client.get("/api/taxonomy")[0] == 200
    finally:
        project.select("primary")

    for path in ("/internal/vod/content-removals", "/actuator/health", "/metrics", "/api/unknown", "/readyz"):
        assert client.get(path)[0] == 404, f"Public route unexpectedly open: {path}"
    assert project.ready("primary"), "Private readiness should remain available"
    status, headers, _ = client.get("/")
    assert status == 200 and headers.get("Strict-Transport-Security"), "HSTS"
    no_ca = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        no_ca.open(client.origin + "/", timeout=4).close()
    except urllib.error.URLError as error:
        assert isinstance(error.reason, ssl.SSLCertVerificationError)
    else:
        raise AssertionError("The client trusted a disposable CA without configuration")

    # In this disposable project only, install a certificate valid for web rather than
    # web-spare. The reserve can start but the controller must refuse to select it.
    events = []
    files = {ext: project.state / f"web-spare.{ext}" for ext in ("crt", "key")}
    saved = {ext: file.read_bytes() for ext, file in files.items()}
    project.compose("stop", "--timeout", "1", "web")
    start = time.monotonic()
    try:
        for ext, file in files.items():
            file.write_bytes((project.state / f"web.{ext}").read_bytes())
        outcome = activate(project, events.append)
        assert outcome == "reserve_not_ready" and project.selected() == "primary"
        assert standby_status(project) == "running" and not project.ready("spare")
    finally:
        project.compose("stop", "--timeout", "1", "web-spare", reserve=True)
        for ext, file in files.items():
            file.write_bytes(saved[ext])
        project.compose("start", "web")
    project.compose("stop", "--timeout", "1", "web")
    try:
        project.compose("rm", "-f", "web-spare", reserve=True)
        missing = activate(project, events.append)
        assert missing == "start_failed" and project.selected() == "primary", f"Unexpected start outcome: {missing}"
    finally:
        project.compose("create", "--no-build", "web-spare", reserve=True)
        project.compose("start", "web")
    deadline = time.monotonic() + 15
    while not project.ready("primary"):
        assert time.monotonic() < deadline, "Primary did not return after the negative controls"
        time.sleep(.4)
    return {"reserve_start_without_container": missing, "invalid_selector_503": True, "public_denials_404": 5, "hsts": True,
            "untrusted_ca_rejected": True, "wrong_spare_tls_name": outcome,
            "wrong_name_wait_ms": round((time.monotonic() - start) * 1000), "events": events}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="Keep only this lab's Compose project for diagnosis")
    parser.add_argument("--prepare-only", action="store_true", help="Resolve and build the isolated profile without starting it")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    LABS.mkdir(mode=0o700, exist_ok=True)
    path = LABS / ("p4-b3-" + uuid.uuid4().hex[:12])
    path.mkdir(mode=0o700)
    report_dir = OUT / path.name
    report_dir.mkdir(mode=0o700)
    print(f"Proyecto de ensayo {path.name} · estado privado en {path}", flush=True)
    # WSL may be running inside a worktree created by Windows Git.
    git = ["git"]
    probe = subprocess.run([*git, "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    if probe.returncode and shutil.which("git.exe"):
        git = ["git.exe"]
        probe = subprocess.run([*git, "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    probe.check_returncode()
    revision = probe.stdout.strip()
    dirty = bool(subprocess.check_output([*git, "status", "--porcelain"], cwd=ROOT, text=True).strip())
    project, origin, pull, manage, env = prepare(path)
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
        project.compose("up", "-d", "--wait", "--wait-timeout", "210", timeout=280)
        project.compose("create", "--no-build", "web-spare", reserve=True)
        client = Client(project, origin)
        deadline = time.monotonic() + 90
        while True:
            core_status = client.get("/api/identity/csrf")[0]
            if (core_status == 200 and project.ready("primary") and project.renders("primary")
                    and client.full_explore()):
                break
            assert time.monotonic() < deadline, f"SSR or providers not ready (CSRF HTTP {core_status})"
            time.sleep(1)
        client.login()
        assert b"/channels/b3fixture" in client.get("/search?q=b3fixture")[2], "Known fixture in SSR search"
        metrics = runpy.run_path(str(ROOT / "labs/p4-a2/catalog_bench.py"))["metrics"]
        core = project.compose("ps", "-q", "core").decode().strip()
        cache_hits_before = metrics(core)["requests_hit"]
        before = client.sample(time.monotonic())
        assert correct(before), "SSR and session before the failure"
        details = []
        for number in range(1, 4):
            result = cycle(project, client, number)
            details.append(result)
            save(report_dir / "partial.json", details)
            print(f"Ronda {number}: recuperación en {result['recovery_ms']} ms", flush=True)
        tests = controls(project, client)
        assert correct(client.sample(time.monotonic())), "Recovery of the fixture after the negative test"
        cache_hits = metrics(core)["requests_hit"] - cache_hits_before
        assert cache_hits > 0, "Expected a Redis Catalog hit during the integrated test"
        report = {"sha": revision, "dirty": dirty, "utc": datetime.now(timezone.utc).isoformat(),
                  "topology": "single Docker host, 2 Gateways, 1 primary SSR and 1 stopped Cold Spare",
                  "ca_sha256": hashlib.sha256((project.state / "ca.crt").read_bytes()).hexdigest(),
                  "rounds": details, "controls": tests, "catalog_cache": {"enabled": True, "hits": cache_hits}}
        save(report_dir / "evidence.json", report)
        print(f"Evidencia {report_dir / 'evidence.json'}", flush=True)
    finally:
        if not args.keep:
            project.compose("down", "--volumes", "--remove-orphans", reserve=True, timeout=120)


if __name__ == "__main__":
    main()
