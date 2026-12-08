"""Compare Explore through the integrated WAF. Run from a Python 3.10+ host."""
import argparse
import csv
import hashlib
import ipaddress
import json
import os
import platform
import socket
import ssl
import statistics
import subprocess
import sys
import threading
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, build_opener


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
STATE = ROOT / "infra/p1/.state-local"
ROUTE = "/api/screens/explore"
PROJECT = "streaming-local"
GATEWAYS = ("gateway", "gateway-2")


def now():
    return datetime.now(timezone.utc)


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def table(path, rows):
    with path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def output(args):
    return subprocess.check_output(args, cwd=ROOT, text=True, encoding="utf-8").strip()


def parse_levels(value):
    levels = [int(level) for level in value.split(",")]
    if min(levels) < 1 or len(levels) != len(set(levels)):
        raise ValueError("Los niveles deben ser enteros positivos distintos.")
    return levels


def fresh(parent, prefix):
    path = parent / (prefix + "-" + now().strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:12])
    path.mkdir(parents=True)
    return path


class CanonicalOrigin(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def verify(origin, ca):
    url = urlsplit(origin)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.path or url.query or url.fragment):
        raise ValueError("Usa el origen HTTPS canónico, sin credenciales, ruta o parámetros.")
    addresses = socket.getaddrinfo(url.hostname, url.port or 443, type=socket.SOCK_STREAM)
    networks = [ipaddress.ip_network(n) for n in
                ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7")]
    if not addresses or any(not any(ipaddress.ip_address(a[4][0]) in n for n in networks) for a in addresses):
        raise ValueError("El origen de este ensayo debe pertenecer al despliegue local o a su LAN.")
    context = ssl.create_default_context(cafile=str(ca))
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context), CanonicalOrigin())
    with opener.open(origin + ROUTE, timeout=8) as response:
        body = json.load(response)
    if body.get("meta", {}).get("partial") is not False:
        raise RuntimeError("Explorar devolvió una pantalla parcial en la comprobación de disponibilidad.")
    # Exclude the per-request correlation ID. Keep only a digest of the public result.
    snapshot = {section: body[section] for section in ("discovery", "vods")}
    streams = snapshot["discovery"].get("data", {}).get("streams", {})
    streams.pop("generatedAtUtc", None)  # Projection response time changes on an identical read.
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


def stats(stop, samples, containers):
    while not stop.is_set():
        try:
            lines = output(["docker", "stats", "--no-stream", "--format",
                            "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}", *containers])
            for line in lines.splitlines():
                name, cpu, mem = line.split("|")
                samples.append(dict(utc=now().isoformat(), container=name,
                                    cpu_percent=float(cpu.rstrip("%")), memory=mem))
        except (OSError, ValueError, subprocess.CalledProcessError):
            return
        stop.wait(5)


def sample(args, parent, replicas, level, repeat, meta, containers=()):
    case = fresh(parent, f"gw{replicas}-vu{level}-r{repeat}")
    case_id = "a1-" + uuid.uuid4().hex[:16]
    save(case / "case.json", {**meta, "replicas": replicas, "vus": level, "repeat": repeat,
                              "token": case_id, "path": ROUTE})
    for phase, seconds in [("warmup", args.warmup), ("measure", args.duration)]:
        folder = case / phase
        folder.mkdir()
        token = case_id + ("-warm" if phase == "warmup" else "-measure")
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("K6_") and k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
        env.update(A1_ORIGIN=args.origin, A1_TOKEN=token, A1_VUS=str(level), A1_SECONDS=str(seconds), A1_PAUSE_MS=str(args.pause_ms),
                   SSL_CERT_FILE=str(args.ca.resolve()))
        # Ignore overrides in the user's k6 config, including TLS bypass, output endpoints and thresholds.
        save(folder / "config.json", {})
        command = [args.k6, "run", "--quiet", "--no-usage-report", "--config", "config.json", str(HERE / "explore.js")]
        started = now()
        stop = threading.Event()
        samples = []
        monitor = threading.Thread(target=stats, args=(stop, samples, containers), daemon=True)
        if phase == "measure" and containers:
            monitor.start()
        try:
            # Account only for k6 after wait4 on POSIX (docker stats is a separate child).
            process = subprocess.Popen(command, cwd=folder, env=env)
            if hasattr(os, "wait4"):
                _, status, usage = os.wait4(process.pid, 0)
                process.returncode = os.waitstatus_to_exitcode(status)
                cpu_seconds = usage.ru_utime + usage.ru_stime
            else:
                process.wait()
                cpu_seconds = None
            if process.returncode:
                raise RuntimeError(f"k6 falló ({process.returncode}). Resultados parciales en {folder}")
        finally:
            stop.set()
            if monitor.is_alive():
                monitor.join(timeout=8)
        result = read(folder / "k6.json")
        t = result["elapsed_ms"] / 1000
        if t <= 0 or result["requests"] == 0:
            raise RuntimeError(f"k6 no completó solicitudes en {folder}")
        result.update(start_utc=started.isoformat(), valid_rps=result["valid"] / t,
                      error_rate=(result["requests"] - result["valid"]) / result["requests"],
                      k6_cpu_percent=100 * cpu_seconds / t if cpu_seconds is not None else None)
        save(folder / "k6.json", result)
        if samples:
            table(folder / "resources.csv", samples)
        if phase == "warmup" and result["valid"] == 0:
            raise RuntimeError(f"Calentamiento sin respuestas válidas. Revisar TLS, ruta y proveedores. {folder}")
    return case


def running(label=None):
    cmd = ["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={PROJECT}"]
    if label:
        cmd += ["--filter", "label=com.docker.compose.service=" + label]
    return output(cmd).split()


def collect(case):
    metadata = read(case / "case.json")
    measurement = read(case / "measure/k6.json")
    token = metadata["token"] + "-measure-"
    since = (datetime.fromisoformat(measurement["start_utc"]) - timedelta(seconds=10)).isoformat()
    counts = Counter()
    seen = set()
    duplicates = 0
    for service in GATEWAYS[:metadata["replicas"]]:
        ids = running(service)
        if len(ids) != 1:
            raise RuntimeError(f"Se esperaba un contenedor activo de {service}. Recoger antes de cambiar la variante.")
        counts[service] = 0
        with subprocess.Popen(["docker", "logs", "--since", since, ids[0]], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace") as logs:
            for line in logs.stdout:
                if token not in line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if (event.get("event") == "gateway_request" and event.get("origin") == "edge"
                        and event.get("method") == "GET" and event.get("route") == "explore"
                        and event.get("instance") == service and event.get("requestId", "").startswith(token)):
                    request_id = event["requestId"]
                    if request_id in seen:
                        duplicates += 1
                    else:
                        seen.add(request_id)
                        counts[service] += 1
            if logs.wait():
                raise RuntimeError("No se pudieron leer los registros de " + service)
    total = sum(counts.values())
    share = counts[GATEWAYS[0]] / total if total else None
    consistent = duplicates == 0 and measurement["valid"] <= total <= measurement["requests"]
    save(case / "distribution.json", dict(counts=counts, ingress=total, duplicates=duplicates, consistent=consistent,
                                           share_first=share))


def report(folder):
    rows = []
    fingerprint = None
    for meta_path in sorted(folder.glob("*/case.json")):
        case = meta_path.parent
        if not (case / "measure/k6.json").is_file():
            continue
        meta = read(meta_path)
        current = tuple(meta[k] for k in ("origin", "sha", "dirty", "dataset", "duration_s", "warmup_s", "k6_version", "generator", "dataset_sha256", "pause_ms"))
        if fingerprint is not None and fingerprint != current:
            raise ValueError("Las corridas difieren en origen, código, generador, tiempos o datos. Separar las series.")
        fingerprint = current
        m = read(case / "measure/k6.json")
        if "valid_rps" not in m:
            continue
        distribution = read(case / "distribution.json") if (case / "distribution.json").exists() else {}
        counts = distribution.get("counts", {})
        share = distribution.get("share_first")
        rows.append(dict(case=case.name, sha=meta["sha"], dataset=meta["dataset"], dataset_sha256=meta["dataset_sha256"],
                         warmup_s=meta["warmup_s"], sample_s=meta["duration_s"], pause_ms=meta["pause_ms"], replicas=meta["replicas"], vus=meta["vus"], repeat=meta["repeat"],
                         requests=m["requests"], valid=m["valid"], valid_rps=m["valid_rps"],
                         p95_ms=m["p95_ms"], mean_ms=m["mean_ms"], error_rate=m["error_rate"],
                         http_errors=m["http_errors"], content_errors=m["content_errors"], http_429=m["http_429"],
                         gateway=counts.get("gateway"), gateway_2=counts.get("gateway-2"),
                         share_first=share, within_40_60=(0.4 <= share <= 0.6 if meta["replicas"] == 2 and share is not None else None), counts_consistent=distribution.get("consistent"), k6_cpu_percent=m["k6_cpu_percent"]))
    if not rows:
        raise ValueError("La carpeta no contiene mediciones terminadas.")
    table(folder / "runs.csv", rows)
    groups = defaultdict(list)
    for row in rows:
        groups[row["replicas"], row["vus"]].append(row)
    points = []
    for (replicas, vus), group in sorted(groups.items()):
        rps = [row["valid_rps"] for row in group]
        repetitions = sorted(row["repeat"] for row in group)
        protocol = (fingerprint[4:6] == (60, 30) and repetitions == list(range(1, len(group) + 1))
                    and len(group) >= 3)
        healthy = all(row["p95_ms"] <= 500 and row["error_rate"] < 0.01 for row in group)
        topology = all(row["counts_consistent"] and row["gateway"] and
                       (replicas == 1 or row["gateway_2"]) for row in group)
        points.append(dict(replicas=replicas, vus=vus, repeats=len(group), protocol=protocol,
                           qos=healthy, topology=bool(topology), median_valid_rps=statistics.median(rps),
                           min_valid_rps=min(rps), max_valid_rps=max(rps),
                           median_p95_ms=statistics.median(row["p95_ms"] for row in group),
                           min_p95_ms=min(row["p95_ms"] for row in group), max_p95_ms=max(row["p95_ms"] for row in group)))
    table(folder / "levels.csv", points)
    eligible = defaultdict(list)
    for p in points:
        peer = next((q for q in points if q["replicas"] != p["replicas"] and q["vus"] == p["vus"]), None)
        if (peer and p["protocol"] and peer["protocol"] and p["topology"] and peer["topology"]
                and p["qos"]):
            eligible[p["replicas"]].append(p["median_valid_rps"])
    capacities = {k: max(v) for k, v in eligible.items()}
    gain = (capacities[2] / capacities[1] - 1) * 100 if capacities.get(1) and capacities.get(2) else None
    save(folder / "comparison.json", {"max_observed_valid_rps": capacities, "gain_percent": gain,
                                       "target_15_percent": gain >= 15 if gain is not None else None})
    print(folder / "runs.csv", flush=True)


def plot(folder):
    """Render the three-repeat p95 range at each VU level. Plotting is optional for the generator."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    with (folder / "levels.csv").open(encoding="utf-8", newline="") as source:
        levels = list(csv.DictReader(source))
    fig, ax = plt.subplots(figsize=(8.4, 4.6), layout="constrained")
    for replicas, color, marker in ((1, "#23466f", "o"), (2, "#b24a1a", "s")):
        group = sorted((r for r in levels if int(r["replicas"]) == replicas), key=lambda r: int(r["vus"]))
        if not group:
            continue
        x = [int(r["vus"]) for r in group]
        y = [float(r["median_p95_ms"]) for r in group]
        ax.plot(x, y, marker=marker, color=color, label=f"{replicas} Gateway" + ("s" if replicas == 2 else ""))
        ax.fill_between(x, [float(r["min_p95_ms"]) for r in group], [float(r["max_p95_ms"]) for r in group],
                        color=color, alpha=0.12)
    ax.set(xticks=sorted({int(r["vus"]) for r in levels}), xlabel="Usuarios virtuales", ylabel="p95 HTTP (ms)",
           title="Explorar · mediana y rango por nivel de carga")
    ax.set_ylim(bottom=0)
    ax.grid(axis="y", alpha=.2)
    ax.legend(frameon=False)
    fig.savefig(folder / "latencia.png", dpi=200)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("series", "sample"):
        p = sub.add_parser(action)
        p.add_argument("--origin", default="https://localhost:3445")
        p.add_argument("--ca", type=Path, default=STATE / "ca.crt")
        p.add_argument("--out", type=Path, default=ROOT / "test-results/p4-a1")
        p.add_argument("--dataset", required=True, help="Etiqueta del conjunto de datos ficticios")
        p.add_argument("--k6", default="k6")
        p.add_argument("--warmup", type=int, default=30)
        p.add_argument("--duration", type=int, default=60)
        p.add_argument("--pause-ms", type=int, default=500, help="Pausa del usuario tras cada lectura")
        if action == "series":
            p.add_argument("--levels", type=parse_levels, default=[1, 3, 5, 10])
            p.add_argument("--repeats", type=int, default=3)
        else:
            p.add_argument("--vus", type=int, required=True)
            p.add_argument("--replicas", type=int, choices=[1, 2], required=True)
            p.add_argument("--repeat", type=int, required=True)
            p.add_argument("--server-sha", required=True, help="SHA desplegado por A1")
    sub.add_parser("collect").add_argument("case", type=Path)
    sub.add_parser("report").add_argument("folder", type=Path)
    sub.add_parser("plot").add_argument("folder", type=Path)
    args = parser.parse_args()
    if args.action == "plot":
        plot(args.folder)
        return
    if args.action == "collect":
        collect(args.case)
        return
    if args.action == "report":
        report(args.folder)
        return
    if min(args.warmup, args.duration, getattr(args, "repeats", 1), getattr(args, "vus", 1),
           getattr(args, "repeat", 1)) < 1:
        parser.error("Los tiempos, VU y repeticiones deben ser positivos.")
    if args.pause_ms < 0:
        parser.error("La pausa debe ser cero o positiva.")
    args.origin = args.origin.rstrip("/")
    meta = dict(origin=args.origin, dataset=args.dataset, duration_s=args.duration, warmup_s=args.warmup, pause_ms=args.pause_ms,
                sha=getattr(args, "server_sha", None) or output(["git", "rev-parse", "HEAD"]),
                dirty=bool(output(["git", "status", "--porcelain"])), generator=platform.node(),
                k6_version=output([args.k6, "version"]))
    if args.action == "sample":
        meta["dataset_sha256"] = verify(args.origin, args.ca)
        print(sample(args, args.out, args.replicas, args.vus, args.repeat, meta))
        return
    folder = fresh(args.out, "series")
    print(folder, flush=True)
    for repeat in range(1, args.repeats + 1):
        for replicas in ((1, 2) if repeat % 2 else (2, 1)):
            subprocess.run([sys.executable, str(ROOT / "infra/local/dev.py"), "up",
                            "--gateway-replicas", str(replicas)], check=True, cwd=ROOT)
            snapshot = verify(args.origin, args.ca)
            if meta.setdefault("dataset_sha256", snapshot) != snapshot:
                raise RuntimeError("Cambió el contenido público de Explorar durante la comparación.")
            containers = running()
            for level in args.levels:
                case = sample(args, folder, replicas, level, repeat, meta, containers)
                collect(case)
                report(folder)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
