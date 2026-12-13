#!/usr/bin/env python3
"""Measure the VOD circuit breaker of each Gateway replica on the local stack (STREAMING-41).

Run from the checkout in Linux or WSL with the local profile up (python3 infra/local/dev.py up).
The script sends Explore reads through the public edge (WAF -> Caddy -> Gateway), injects one VOD
fault, keeps the traffic while the circuits open, probe and reopen, restores VOD and waits until every
replica is closed again. VOD is always restored, even if the run fails.

Each response is attributed to its replica with the Gateway's own logs (same requestId), so every
timeline is per replica: eligible failures, opening, partial responses, one probe per interval and
the first complete response. Evidence keeps only route metadata, never cookies or credentials.

    python3 labs/p4-c6/breaker.py                 # fault: VOD paused (hangs until the 3 s budget)
    python3 labs/p4-c6/breaker.py --fault stop    # fault: VOD stopped (refused connection)
    python3 labs/p4-c6/breaker.py --isolated      # isolated rehearsal of labs/p4-c6/aislado
    python3 labs/p4-c6/breaker.py --analyze test-results/p4-c6/<run>/raw.json
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import ssl
import statistics
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[2]
STATE = Path(os.environ.get("STREAMING_STATE", ROOT / "infra/p1/.state-local")).expanduser()
PROJECT = os.environ.get("STREAMING_PROJECT", "streaming-local")
ISOLATED = ("vaulttv-c6", "http://127.0.0.1:18080")
OUT = ROOT / "test-results" / "p4-c6"
PATH = "/api/screens/explore"
REPLICAS = ("gateway", "gateway-2")


def iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="milliseconds")


def epoch(value):
    """RFC 3339 with up to nanoseconds, as written by Docker and Go."""
    match = re.fullmatch(r"(.+?)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)", value)
    head, fraction, zone = match.groups()
    zone = "+00:00" if zone == "Z" else zone
    return datetime.fromisoformat(f"{head}.{(fraction or '0')[:6].ljust(6, '0')}{zone}").timestamp()


def docker(*args, check=True):
    return subprocess.run(["docker", *args], check=check, capture_output=True, text=True, timeout=120).stdout.strip()


def container(service):
    found = docker("ps", "-a", "-q", "--filter", f"label=com.docker.compose.project={PROJECT}",
                   "--filter", f"label=com.docker.compose.service={service}").split()
    if len(found) != 1:
        raise SystemExit(f"{service}: expected one container in {PROJECT}, found {len(found)}. Run dev.py up first.")
    return found[0]


def settings(gateway):
    env = json.loads(docker("inspect", "-f", "{{json .Config.Env}}", gateway))
    values = dict(item.split("=", 1) for item in env if "=" in item)
    return {"failures": int(values.get("GATEWAY_VOD_BREAKER_FAILURES") or 5),
            "openSeconds": values.get("GATEWAY_VOD_BREAKER_OPEN") or "15s",
            "instance": values.get("GATEWAY_INSTANCE_ID", "?")}


class Edge:
    def __init__(self, origin=None):
        handlers = [urllib.request.ProxyHandler({})]
        if origin is None:
            env = dict(line.split("=", 1) for line in (STATE / "environment.env").read_text().splitlines() if "=" in line)
            origin = env["WEB_ORIGIN"]
            tls = ssl.create_default_context(cafile=str(STATE / "ca.crt"))
            tls.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
            handlers.append(urllib.request.HTTPSHandler(context=tls))
        self.origin = origin
        self.http = urllib.request.build_opener(*handlers)
        self.responses, self.lock = [], threading.Lock()

    def explore(self, phase):
        sent = time.time()
        request = urllib.request.Request(self.origin + PATH, headers={
            "Accept": "application/json", "X-Request-ID": "c6_" + uuid.uuid4().hex[:24]})
        record = {"phase": phase, "sent": sent}
        try:
            with self.http.open(request, timeout=15) as response:
                status, body = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, body = error.code, error.read()
        except OSError as error:
            status, body = 0, str(error).encode()
        record.update(status=status, latencyMs=round((time.time() - sent) * 1000))
        try:
            screen = json.loads(body)
            record.update(requestId=screen.get("meta", {}).get("requestId") or screen.get("requestId"),
                          partial=screen.get("meta", {}).get("partial"),
                          vods=screen.get("vods", {}).get("status"),
                          vodsCode=(screen.get("vods", {}).get("error") or {}).get("code"),
                          discovery=screen.get("discovery", {}).get("status"))
        except (ValueError, AttributeError):
            record["body"] = body[:120].decode("utf-8", "replace")
        with self.lock:
            self.responses.append(record)
        return record


def traffic(edge, phase, seconds, rate, stop=None):
    """Fire `rate` reads per second for `seconds` (or until stop()), without waiting for slow ones."""
    with ThreadPoolExecutor(max_workers=64) as pool:
        end = time.time() + seconds
        while time.time() < end and not (stop and stop()):
            pool.submit(edge.explore, phase)
            time.sleep(1 / rate)


def gateway_events(since):
    """Breaker and request events of both replicas from their own logs, plus the calls VOD received
    when VOD writes them (the isolated stand-in does)."""
    events = []
    for service in (*REPLICAS, "vod"):
        lines = docker("logs", "--since", iso(since - 1), container(service), check=False)
        for line in lines.splitlines():
            if not line.startswith("{"):
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("event") == "vod_request":
                events.append({k: event[k] for k in ("time", "event", "requestId") if k in event} | {"service": service})
            elif str(event.get("event", "")).startswith("circuit_") or (
                    event.get("event") == "gateway_request" and event.get("route") == "explore"):
                keep = ("time", "event", "instance", "requestId", "from", "to", "status", "consecutiveFailures",
                        "threshold", "openForMs", "state")
                events.append({k: event[k] for k in keep if k in event} | {"service": service})
    return events


def analyze(raw):
    """Per-replica timeline and the checks of STREAMING-41."""
    marks, responses, events = raw["marks"], raw["responses"], raw["events"]
    owner = {e["requestId"]: e["instance"] for e in events if e["event"] == "gateway_request"}
    # Window membership uses the Gateway's own arrival time, on the same clock as its breaker events:
    # the client clock (Windows, WSL) can differ from the Docker VM by tens of milliseconds.
    arrival = {e["requestId"]: epoch(e["time"]) for e in events if e["event"] == "gateway_request"}
    by_request = {}
    for e in events:
        by_request.setdefault(e.get("requestId"), []).append(e["event"])
    report = {"marks": {k: iso(v) for k, v in marks.items()}, "replicas": {}, "checks": {}}
    ok = True
    for instance in sorted({e["instance"] for e in events if e["event"] == "gateway_request"}):
        mine = sorted((e for e in events if e.get("instance") == instance and e["event"] != "gateway_request"),
                      key=lambda e: e["time"])
        served = [r for r in responses if owner.get(r.get("requestId")) == instance]
        timeline = []
        for e in mine:
            if e["event"] in ("circuit_state", "circuit_probe", "circuit_failure"):
                row = {"t": e["time"], "event": e["event"], "requestId": e["requestId"]}
                row.update({k: e[k] for k in ("from", "to", "status", "consecutiveFailures") if k in e})
                timeline.append(row)
        states = [e for e in mine if e["event"] == "circuit_state"]
        openings = [e for e in states if e["to"] == "OPEN"]
        first_open = openings[0] if openings else None
        # Every OPEN interval: from the opening to the next OPEN>HALF_OPEN.
        windows, current = [], None
        for e in states:
            if e["to"] == "OPEN":
                current = epoch(e["time"])
            elif e["from"] == "OPEN" and current is not None:
                windows.append((current, epoch(e["time"])))
                current = None
        if current is not None:
            windows.append((current, float("inf")))
        # The request that triggers OPEN>HALF_OPEN arrives just before that event: it is the probe.
        inside = [r for r in served if any(a <= arrival[r["requestId"]] < b for a, b in windows)
                  and "circuit_probe" not in by_request.get(r["requestId"], [])]
        ordinary_inside = [r for r in inside if "circuit_short_circuit" not in by_request.get(r["requestId"], [])]
        vod_side = {e["requestId"] for e in events if e["event"] == "vod_request"}
        vod_calls_inside = [r for r in inside if r["requestId"] in vod_side]
        bad_partial = [r for r in inside if not (r["status"] == 200 and r["partial"] is True and
                                                  r["vodsCode"] == "VOD_UNAVAILABLE" and r["discovery"] == "AVAILABLE")]
        half_opens = [e for e in states if e["to"] == "HALF_OPEN"]
        probes = [e for e in mine if e["event"] == "circuit_probe"]
        closed = [e for e in states if e["to"] == "CLOSED"]
        complete_after = None
        if closed:
            close_t = epoch(closed[-1]["time"])
            after = [r for r in served if arrival[r["requestId"]] >= close_t - 0.5 and r["status"] == 200 and r["partial"] is False]
            complete_after = min(after, key=lambda r: arrival[r["requestId"]]) if after else None
        failing = [r["latencyMs"] for r in served if r["phase"] == "fault" and first_open and
                   arrival[r["requestId"]] < epoch(first_open["time"]) and "circuit_short_circuit" not in by_request.get(r["requestId"], [])]
        shorted = [r["latencyMs"] for r in inside if "circuit_short_circuit" in by_request.get(r["requestId"], [])]
        baseline = [r["latencyMs"] for r in served if r["phase"] == "baseline"]
        checks = {
            "baselineComplete": bool(baseline) and all(r["status"] == 200 and r["partial"] is False
                                                       for r in served if r["phase"] == "baseline"),
            "opensAtThreshold": bool(first_open) and first_open.get("consecutiveFailures") == raw["settings"]["failures"],
            "zeroOrdinaryVodCallsWhileOpen": bool(inside) and not ordinary_inside,
            "partialWhileOpenWithDiscovery": bool(inside) and not bad_partial,
            "oneProbePerHalfOpen": bool(half_opens) and len(probes) == len(half_opens),
            "returnsToComplete": bool(closed) and complete_after is not None,
        }
        if vod_side:
            checks["vodReceivedNothingWhileOpen"] = bool(inside) and not vod_calls_inside
        ok &= all(checks.values())
        median = lambda xs: round(statistics.median(xs)) if xs else None  # noqa: E731
        report["replicas"][instance] = {
            "checks": checks,
            "requests": len(served), "requestsWhileOpen": len(inside), "ordinaryVodCallsWhileOpen": len(ordinary_inside),
            "vodSideCallsWhileOpen": len(vod_calls_inside) if vod_side else None,
            "openings": len(openings), "probes": len(probes),
            "firstOpening": first_open and first_open["time"],
            "msFromFaultToOpening": first_open and round((epoch(first_open["time"]) - marks["fault"]) * 1000),
            "closed": closed and closed[-1]["time"],
            "msFromRestoreToClosed": closed and "restored" in marks and round((epoch(closed[-1]["time"]) - marks["restored"]) * 1000),
            "firstCompleteAfterClose": complete_after and {"requestId": complete_after["requestId"],
                                                          "arrived": iso(arrival[complete_after["requestId"]])},
            "latencyMedianMs": {"baseline": median(baseline), "failingBeforeOpen": median(failing), "shortCircuited": median(shorted)},
            "timeline": timeline,
        }
    report["checks"]["allReplicasPass"] = ok and len(report["replicas"]) == len(REPLICAS)
    report["settings"] = raw["settings"]
    return report


def markdown(report):
    lines = [f"# Circuit Breaker VOD · {report['settings']['fault']}", "",
             f"Umbral {report['settings']['failures']} fallos, abierto {report['settings']['openSeconds']}.", "",
             "| Marca | Hora (UTC) |", "| --- | --- |"]
    lines += [f"| {k} | {v} |" for k, v in report["marks"].items()]
    for name, replica in report["replicas"].items():
        lines += ["", f"## {name}", "", "| Comprobación | Resultado |", "| --- | --- |"]
        lines += [f"| {k} | {'sí' if v else 'NO'} |" for k, v in replica["checks"].items()]
        lat = replica["latencyMedianMs"]
        lines += ["", f"Peticiones: {replica['requests']} · con el circuito abierto: {replica['requestsWhileOpen']} · "
                      f"llamadas ordinarias a VOD con el circuito abierto: {replica['ordinaryVodCallsWhileOpen']}.",
                  f"Mediana de latencia (ms): sano {lat['baseline']}, fallando {lat['failingBeforeOpen']}, "
                  f"cortocircuitada {lat['shortCircuited']}.",
                  f"Del fallo a la apertura: {replica['msFromFaultToOpening']} ms · de la restauración al cierre: "
                  f"{replica['msFromRestoreToClosed']} ms.", "", "| Hora | Evento | Detalle | requestId |", "| --- | --- | --- | --- |"]
        for row in replica["timeline"]:
            detail = " ".join(f"{k}={row[k]}" for k in ("from", "to", "status", "consecutiveFailures") if k in row)
            lines.append(f"| {row['t']} | {row['event']} | {detail} | {row['requestId']} |")
    lines += ["", f"Resultado global: {'APROBADO' if report['checks']['allReplicasPass'] else 'NO APROBADO'}"]
    return "\n".join(lines) + "\n"


def run(args):
    global PROJECT
    if args.isolated:
        PROJECT = ISOLATED[0]
    gateways = {service: container(service) for service in REPLICAS}
    vod = container("vod")
    config = settings(gateways["gateway"])
    if config != {**settings(gateways["gateway-2"]), "instance": config["instance"]}:
        raise SystemExit("Both replicas must run the same breaker settings")
    if docker("inspect", "-f", "{{.State.Status}}", vod) != "running":
        raise SystemExit("VOD must be running before the rehearsal")
    open_seconds = float(config["openSeconds"].rstrip("s"))
    edge = Edge(ISOLATED[1] if args.isolated else None)
    marks = {"start": time.time()}
    faulted = False
    try:
        for _ in range(args.baseline):
            edge.explore("baseline")
        marks["fault"] = time.time()
        docker("pause" if args.fault == "pause" else "stop", vod)
        faulted = True
        # Enough traffic to open both circuits, stay open, probe once (still failing) and reopen.
        traffic(edge, "fault", open_seconds * 1.7 + 5, args.rate)
        marks["restore"] = time.time()
        docker("unpause" if args.fault == "pause" else "start", vod)
        faulted = False
        deadline = time.time() + 90
        while docker("inspect", "-f", "{{if .State.Health}}{{.State.Health.Status}}{{else}}healthy{{end}}", vod) != "healthy":
            if time.time() > deadline:
                raise SystemExit("VOD did not become healthy again")
            time.sleep(0.5)
        marks["restored"] = time.time()

        def recovered():
            closed = {e["instance"] for e in gateway_events(marks["restored"])
                      if e["event"] == "circuit_state" and e.get("to") == "CLOSED"}
            return len(closed) == len(REPLICAS)
        checker = {"last": 0.0, "done": False}

        def stop():
            if time.time() - checker["last"] > 2:
                checker["last"], checker["done"] = time.time(), recovered()
            return checker["done"]
        traffic(edge, "recovery", open_seconds + 45, args.rate, stop)
        for _ in range(args.baseline):
            edge.explore("after")
        marks["end"] = time.time()
    finally:
        if faulted:
            docker("unpause" if args.fault == "pause" else "start", vod, check=False)
    time.sleep(1)
    raw = {"settings": {**config, "fault": args.fault, "rate": args.rate, "project": PROJECT}, "marks": marks,
           "responses": edge.responses, "events": gateway_events(marks["start"])}
    folder = OUT / datetime.now(timezone.utc).strftime(f"%Y%m%dT%H%M%SZ-{'aislado' if args.isolated else 'local'}-{args.fault}")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "raw.json").write_text(json.dumps(raw, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return folder, raw


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fault", choices=("pause", "stop"), default="pause")
    parser.add_argument("--rate", type=float, default=4.0, help="Explore reads per second during the fault")
    parser.add_argument("--baseline", type=int, default=20, help="Sequential reads before and after")
    parser.add_argument("--isolated", action="store_true", help="Use the rehearsal of labs/p4-c6/aislado")
    parser.add_argument("--analyze", type=Path, help="Re-analyze a saved raw.json instead of running")
    args = parser.parse_args()
    if args.analyze:
        folder, raw = args.analyze.parent, json.loads(args.analyze.read_text(encoding="utf-8"))
    else:
        folder, raw = run(args)
    report = analyze(raw)
    (folder / "evidence.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (folder / "timeline.md").write_text(markdown(report), encoding="utf-8")
    for name, replica in report["replicas"].items():
        print(name, json.dumps(replica["checks"]), "open:", replica["requestsWhileOpen"],
              "ordinary VOD calls while open:", replica["ordinaryVodCallsWhileOpen"])
    print("PASS" if report["checks"]["allReplicasPass"] else "FAIL", folder)
    raise SystemExit(0 if report["checks"]["allReplicasPass"] else 1)


if __name__ == "__main__":
    main()
