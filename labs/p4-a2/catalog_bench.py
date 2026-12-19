"""Compare the public catalog through the integrated WAF with Redis off, cold and warm."""
import argparse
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
import time
import uuid
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPSHandler, ProxyHandler, build_opener


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "p4-a1"))
from bench import CanonicalOrigin, ROOT, STATE, fresh, now, output, parse_levels, read, running, save, stats, table


PATH = "/api/taxonomy"
CACHE_TTL_S = 5
COUNTERS = {"requests": ("hit", "miss", "bypass", "fallback"), "sql": ("snapshot", "version"),
            "errors": ("read", "write", "synchronize")}


def catalog(origin, ca):
    url = urlsplit(origin)
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.path or url.query or url.fragment:
        raise ValueError("Usa el origen HTTPS del perfil local, sin ruta ni credenciales.")
    addresses = socket.getaddrinfo(url.hostname, url.port or 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(row[4][0]).is_private for row in addresses):
        raise ValueError("El origen debe corresponder al despliegue local o a su LAN.")
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=ssl.create_default_context(cafile=str(ca))),
                          CanonicalOrigin())
    with opener.open(origin + PATH, timeout=8) as response:
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            raise ValueError("El preflight no obtuvo una respuesta pública JSON de Catálogo.")
        if "no-cache" not in {part.strip() for part in response.headers.get("Cache-Control", "").lower().split(",")}:
            raise ValueError("El preflight no encontró Cache-Control: no-cache.")
        body = json.load(response)
    if set(body) != {"catalogVersion", "categories", "tags"} or type(body["catalogVersion"]) is not int:
        raise ValueError("El Catálogo difiere del contrato esperado.")
    for key in ("categories", "tags"):
        if not body[key] or not all(set(x) == {"id", "name", "active"} and x["active"] is True
                                    and x["id"] and x["name"] for x in body[key]):
            raise ValueError("El Catálogo de ensayo debe tener listas válidas y no vacías.")
    return body


def metrics(core):
    get = r"""set -e
exec 3<>/dev/tcp/127.0.0.1/9181
printf 'GET /taxonomy-metrics HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n' >&3
IFS= read -r status <&3
[[ "$status" == "HTTP/1.1 200 "* ]]
while IFS= read -r header <&3 && [[ "$header" != $'\r' ]]; do :; done
cat <&3
"""
    data = json.loads(subprocess.check_output(["docker", "exec", core, "bash", "-c", get],
                                              cwd=ROOT, timeout=5))
    return {f"{group}_{name}": int(data[group][name]) for group, names in COUNTERS.items() for name in names}


def deploy(replicas, enabled):
    env = dict(os.environ, CATALOG_CACHE_ENABLED=str(enabled).lower(), CATALOG_METRICS_ENABLED="true")
    subprocess.run([sys.executable, str(ROOT / "infra/local/dev.py"), "up", "--gateway-replicas",
                    str(replicas)], cwd=ROOT, env=env, check=True)
    cores = running("core")
    if len(cores) != 1:
        raise RuntimeError("La serie de Catálogo necesita un único Core con contadores de ensayo.")
    return cores[0]


def run_k6(args, folder, fixture, mode, vus, seconds, containers=()):
    folder.mkdir()
    env = {key: value for key, value in os.environ.items()
           if not key.startswith("K6_") and key.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
    env.update(A2_ORIGIN=args.origin, A2_FIXTURE=str(fixture), A2_MODE=mode, A2_VUS=str(vus),
               A2_SECONDS=str(seconds), A2_PAUSE_MS=str(args.pause_ms),
               A2_CASE="a2-" + uuid.uuid4().hex[:16], SSL_CERT_FILE=str(args.ca.resolve()))
    save(folder / "config.json", {})
    command = [args.k6, "run", "--quiet", "--no-usage-report", "--config", "config.json", str(HERE / "catalog.js")]
    stop = threading.Event()
    samples = []
    monitor = threading.Thread(target=stats, args=(stop, samples, containers), daemon=True)
    if containers:
        monitor.start()
    started = now()
    try:
        with subprocess.Popen(command, cwd=folder, env=env) as process:
            if hasattr(os, "wait4"):
                _, status, usage = os.wait4(process.pid, 0)
                process.returncode = os.waitstatus_to_exitcode(status)
                cpu_seconds = usage.ru_utime + usage.ru_stime
            else:
                process.wait()
                cpu_seconds = None
            if process.returncode:
                raise RuntimeError(f"k6 terminó con código {process.returncode} en {folder}")
    finally:
        stop.set()
        if monitor.is_alive():
            monitor.join(timeout=8)
    result = read(folder / "k6.json")
    elapsed_s = result["elapsed_ms"] / 1000
    if result["requests"] < 1 or elapsed_s <= 0:
        raise ValueError(f"No hubo solicitudes medibles en {folder}")
    result.update(start_utc=started.isoformat(), valid_rps=result["valid"] / elapsed_s,
                  error_rate=(result["requests"] - result["valid"]) / result["requests"],
                  k6_cpu_percent=100 * cpu_seconds / elapsed_s if cpu_seconds is not None else None)
    save(folder / "k6.json", result)
    if samples:
        table(folder / "resources.csv", samples)
    return result


def measure(args, root, fixture, core, metadata, mode, level, repeat):
    case = fresh(root, f"{mode}-vu{level}-r{repeat}")
    save(case / "case.json", dict(metadata, mode=mode, vus=level, repeat=repeat))
    if mode == "cold":
        time.sleep(CACHE_TTL_S + 0.2)
    else:
        warmup = run_k6(args, case / "warmup", fixture, mode, level, args.warmup)
        if warmup["valid"] == 0:
            raise RuntimeError(f"Calentamiento sin respuestas de contrato válidas en {case}")
    before = metrics(core)
    result = run_k6(args, case / "measure", fixture, mode, level, args.duration, running())
    after = metrics(core)
    delta = {key: after[key] - value for key, value in before.items()}
    requests_counted = sum(delta[f"requests_{name}"] for name in COUNTERS["requests"])
    # Any unrelated catalog traffic or counter reset makes this sample ineligible for comparison.
    consistent = (all(value >= 0 for value in delta.values())
                  and result["valid"] <= requests_counted <= result["requests"] - result["http_429"])
    if mode == "cold":
        consistent = consistent and result["valid"] == delta["sql_snapshot"] == delta["requests_miss"] == 1
    elif mode == "off":
        consistent = consistent and delta["requests_bypass"] == requests_counted
    else:
        consistent = consistent and delta["requests_hit"] > 0 and delta["requests_bypass"] == 0
    sql = delta["sql_snapshot"] + delta["sql_version"]
    save(case / "metrics.json", dict(before=before, after=after, delta=delta))
    save(case / "row.json", dict(case=case.name, **metadata, mode=mode, vus=level, repeat=repeat,
                                 **result, **delta, consistent=consistent,
                                 sql_per_valid=sql / result["valid"] if result["valid"] else None,
                                 hit_rate=delta["requests_hit"] / requests_counted if requests_counted else None))
    report(root)


def report(folder):
    rows = [read(path) for path in sorted(folder.glob("*/row.json"))]
    if not rows:
        raise ValueError("La serie todavía no contiene mediciones.")
    keys = ("sha", "dirty", "dataset_sha256", "origin", "replicas", "k6_version", "warmup_s", "duration_s", "pause_ms")
    if len({tuple(row[key] for key in keys) for row in rows}) != 1:
        raise ValueError("La serie mezcla código, catálogos, topologías o parámetros.")
    table(folder / "runs.csv", rows)
    groups = defaultdict(list)
    for row in rows:
        if row["consistent"] and row["sql_per_valid"] is not None and row["p95_ms"] is not None:
            groups[row["mode"], row["vus"]].append(row)
    levels = []
    for (mode, vus), group in sorted(groups.items()):
        levels.append(dict(mode=mode, vus=vus, repeats=len(group),
                           median_sql_per_valid=statistics.median(r["sql_per_valid"] for r in group),
                           median_valid_rps=statistics.median(r["valid_rps"] for r in group),
                           median_p95_ms=statistics.median(r["p95_ms"] for r in group),
                           min_p95_ms=min(r["p95_ms"] for r in group), max_p95_ms=max(r["p95_ms"] for r in group),
                           median_hit_rate=statistics.median(r["hit_rate"] or 0 for r in group)))
    if levels:
        table(folder / "levels.csv", levels)
    comparisons = []
    for vus in sorted({row["vus"] for row in levels}):
        off = groups.get(("off", vus), [])
        hot = groups.get(("hot", vus), [])
        if not off or len(off) != len(hot) or {r["repeat"] for r in off} != {r["repeat"] for r in hot}:
            continue
        before = statistics.median(row["sql_per_valid"] for row in off)
        after = statistics.median(row["sql_per_valid"] for row in hot)
        reduction = (1 - after / before) * 100 if before else None
        comparisons.append(dict(vus=vus, repeats=len(off), sql_off=before, sql_hot=after,
                                reduction_percent=reduction, target_50_percent=reduction >= 50 if before else None))
    save(folder / "comparison.json", dict(rows=len(rows), inconsistent=sum(not r["consistent"] for r in rows),
                                          comparisons=comparisons))


def plot(folder):
    import csv
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    with (folder / "levels.csv").open(encoding="utf-8", newline="") as source:
        levels = list(csv.DictReader(source))
    fig, ax = plt.subplots(figsize=(8.4, 4.6), layout="constrained")
    for mode, color, label in (("off", "#26476d", "Caché apagada"), ("hot", "#177966", "Caché caliente")):
        group = [row for row in levels if row["mode"] == mode]
        if not group:
            continue
        x = [int(row["vus"]) for row in group]
        ax.plot(x, [float(row["median_p95_ms"]) for row in group], "o-", color=color, label=label)
        ax.fill_between(x, [float(row["min_p95_ms"]) for row in group],
                        [float(row["max_p95_ms"]) for row in group], color=color, alpha=.15)
    ax.set(xlabel="Usuarios virtuales", ylabel="p95 HTTP (ms)", title="Catálogo · mediana y rango de p95")
    ax.set_ylim(bottom=0)
    ax.grid(axis="y", alpha=.2)
    ax.legend(frameon=False)
    fig.savefig(folder / "latencia.png", dpi=200)
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    series = sub.add_parser("series")
    series.add_argument("--dataset", required=True)
    series.add_argument("--origin", default="https://localhost:3445")
    series.add_argument("--ca", type=Path, default=STATE / "ca.crt")
    series.add_argument("--k6", default="k6")
    series.add_argument("--out", type=Path, default=ROOT / "test-results/p4-a2")
    series.add_argument("--replicas", type=int, choices=(1, 2), default=2)
    series.add_argument("--levels", type=parse_levels, default=[1, 3, 5, 10])
    series.add_argument("--warmup", type=int, default=30)
    series.add_argument("--duration", type=int, default=60)
    series.add_argument("--repeats", type=int, default=3)
    series.add_argument("--cold-repeats", type=int, default=3)
    series.add_argument("--pause-ms", type=int, default=500)
    for action in ("report", "plot"):
        sub.add_parser(action).add_argument("folder", type=Path)
    args = parser.parse_args()
    if args.action != "series":
        (report if args.action == "report" else plot)(args.folder)
        return
    if min(args.warmup, args.duration, args.repeats, args.cold_repeats) < 1 or args.pause_ms < 0:
        parser.error("Tiempos y repeticiones deben ser positivos. La pausa puede ser cero.")
    args.origin = args.origin.rstrip("/")
    root = fresh(args.out, "catalogo")
    fixture = (root / "catalog.json").resolve()
    print(root, flush=True)
    body = None
    for repeat in range(1, args.repeats + 1):
        for mode in (("off", "hot") if repeat % 2 else ("hot", "off")):
            core = deploy(args.replicas, mode == "hot")
            current = catalog(args.origin, args.ca)
            if body is None:
                body = current
                save(fixture, body)
                metadata = dict(sha=output(["git", "rev-parse", "HEAD"]), origin=args.origin,
                                dirty=bool(output(["git", "status", "--porcelain"])),
                                dataset=args.dataset, dataset_sha256=hashlib.sha256(fixture.read_bytes()).hexdigest(),
                                generator_os=platform.system(), generator_cpu=os.cpu_count(),
                                same_host=True, replicas=args.replicas, ttl_s=CACHE_TTL_S,
                                k6_version=output([args.k6, "version"]), warmup_s=args.warmup,
                                duration_s=args.duration, pause_ms=args.pause_ms)
                save(root / "series.json", metadata)
            elif current != body:
                raise RuntimeError("Cambió el catálogo público entre variantes.")
            for level in args.levels:
                measure(args, root, fixture, core, metadata, mode, level, repeat)
    core = deploy(args.replicas, True)
    if catalog(args.origin, args.ca) != body:
        raise RuntimeError("Cambió el catálogo público antes de medir el primer acceso.")
    for repeat in range(1, args.cold_repeats + 1):
        measure(args, root, fixture, core, metadata, "cold", 1, repeat)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
