#!/usr/bin/env python3
"""Demostraciones cortas de Vault TV usando el checkout del operador."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener
from uuid import uuid4


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CLOUD = ROOT / "infra/cloud"
STATE = CLOUD / ".state"


def show(message):
    print(message, flush=True)


class PublicClient:
    def __init__(self, nodes):
        self.origin = "https://" + nodes.inventory["edge"]["public_host"] + ":3445"
        context = ssl.create_default_context()
        # The public entry uses Let's Encrypt. Python from python.org on macOS ships without
        # system roots, so add certifi's bundle when it is installed.
        try:
            import certifi
            context.load_verify_locations(cafile=certifi.where())
        except ImportError:
            if not context.get_ca_certs() and sys.platform == "darwin":
                roots = subprocess.run(["security", "find-certificate", "-a", "-p",
                                        "/System/Library/Keychains/SystemRootCertificates.keychain"],
                                       capture_output=True, text=True, check=False).stdout
                if roots:
                    context.load_verify_locations(cadata=roots)
        ca = STATE / "ca.crt"
        if ca.is_file():
            context.load_verify_locations(cafile=str(ca))
        self.opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context))

    def get(self, path):
        request_id = "demo-" + uuid4().hex[:12]
        accept = "text/html" if path == "/" else "application/json"
        request = Request(self.origin + path, headers={"X-Request-ID": request_id, "Accept": accept})
        started = time.monotonic()
        try:
            with self.opener.open(request, timeout=5) as response:
                status, body = response.status, response.read()
                request_id = response.headers.get("X-Request-ID") or request_id
        except HTTPError as error:
            status, body = error.code, b""
            request_id = error.headers.get("X-Request-ID") or request_id
        except (URLError, TimeoutError) as error:
            show(f"Petición sin respuesta HTTP · {error}")
            status, body = 0, b""
        return request_id, status, body, (time.monotonic() - started) * 1000


def gateway_traces(nodes, request_ids):
    def read(node):
        service = "gateway" if node == "app-a" else "gateway-2"
        output = nodes.ssh(node, f"docker logs --since 3m streaming-local-{service}-1 2>&1",
                           timeout=15, check=False, label="trazas del Gateway")
        matched = {}
        for line in output.splitlines():
            if not line.startswith("{"):
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if (row.get("event") == "gateway_request" and row.get("origin") == "edge"
                    and row.get("requestId") in request_ids):
                matched[row["requestId"]] = row
        return matched

    traces = {}
    for node_traces in nodes.each(read, ["app-a", "app-b"]).values():
        traces.update(node_traces)
    return traces


def reparto(nodes, client, expected):
    results = [client.get("/api/screens/explore") for _ in range(12)]
    traces = gateway_traces(nodes, {row[0] for row in results})
    counts, complete = Counter(), 0
    for request_id, status, body, elapsed in results:
        try:
            data = json.loads(body)
        except ValueError:
            data = {}
        meta, discovery, vods = (data.get(key) or {} for key in ("meta", "discovery", "vods"))
        valid = (status == 200 and meta.get("requestId") == request_id and meta.get("partial") is False
                 and discovery.get("status") == "AVAILABLE"
                 and isinstance(discovery.get("data", {}).get("streams", {}).get("items"), list)
                 and vods.get("status") in ("AVAILABLE", "EMPTY")
                 and isinstance(vods.get("data", {}).get("items"), list))
        instance = traces.get(request_id, {}).get("instance", "sin traza")
        counts[instance] += 1
        complete += valid
        show(f"{request_id}  {instance:12} HTTP {status:3}  completa={valid!s:5}  {elapsed:6.0f} ms")
    show(f"Reparto {dict(counts)} · completas {complete}/{len(results)}")
    if set(counts) != expected or complete != len(results):
        raise RuntimeError("La salida difiere de las réplicas o respuestas completas esperadas.")


# 8 parallel clients stay below the WAF quota of 100 requests/s per client IP.
CACHE_WORKERS = int(os.environ.get("DEMO_USUARIOS", "8"))
CACHE_SECONDS = 20
CACHE_WARMUP = 10


def burst(client, path, workers, seconds):
    deadline = time.monotonic() + seconds

    def loop():
        rows = []
        while time.monotonic() < deadline:
            rows.append(client.get(path))
        return rows

    with ThreadPoolExecutor(workers) as pool:
        return [row for rows in pool.map(lambda _: loop(), range(workers)) for row in rows]


def cpu_usage(nodes):
    """CPU time (µs) each Catálogo container has used, read from its cgroup on the core node."""
    output = nodes.ssh("core", "for s in core-db core catalog-cache; do "
                       "id=$(docker inspect -f '{{.Id}}' streaming-local-$s-1); "
                       "echo $s $(awk '/^usage_usec/{print $2}' /sys/fs/cgroup/system.slice/docker-$id.scope/cpu.stat); done",
                       label="CPU de Catálogo")
    return {name: int(value) for name, value in (line.split() for line in output.splitlines() if line.strip())}


def cache(nodes, client, harness, deployment):
    keys = ("CATALOG_CACHE_ENABLED", "CATALOG_METRICS_ENABLED")
    original = nodes.ssh("edge", f"grep -E '^({'|'.join(keys)})=' {deployment.STATE}/environment.env || true",
                         label="modo inicial del Catálogo")
    settings = dict(line.split("=", 1) for line in original.splitlines())

    def sample(enabled):
        label = "caliente" if enabled else "apagada"
        show(f"Configurando caché {label} y esperando Core…")
        # Restart Core in both modes so each side starts from the same cold JVM.
        harness.core_mode(nodes, enabled)
        # Core reports healthy a few seconds before the Gateways reach it again after the restart.
        deadline = time.monotonic() + 45
        while True:
            _, warm_status, warm_body, _ = client.get("/api/taxonomy")
            if warm_status == 200 or time.monotonic() > deadline:
                break
            time.sleep(2)
        if warm_status != 200:
            raise RuntimeError(f"Catálogo devolvió HTTP {warm_status} al preparar la muestra.")
        fixture = json.loads(warm_body)
        # Core was just restarted: warm the JVM, TLS sessions and the cache before measuring.
        show(f"  Calentando Core {CACHE_WARMUP} s (no se mide)…")
        burst(client, "/api/taxonomy", CACHE_WORKERS, CACHE_WARMUP)
        before, cpu_before = harness.counters(nodes), cpu_usage(nodes)
        show(f"  {CACHE_WORKERS} usuarios piden /api/taxonomy durante {CACHE_SECONDS} s…")
        results = burst(client, "/api/taxonomy", CACHE_WORKERS, CACHE_SECONDS)
        after, cpu_after = harness.counters(nodes), cpu_usage(nodes)
        valid = sum(status == 200 and json.loads(body) == fixture for _, status, body, _ in results)
        delta = {name: value - before[name] for name, value in after.items()}
        sql = delta["sql_snapshot"] + delta["sql_version"]
        counted = sum(delta[f"requests_{state}"] for state in ("hit", "miss", "bypass", "fallback"))
        # A client timeout still reaches Core, so allow 1 % of lost responses.
        lost = max(len(results) - valid, counted - valid)
        if counted < valid or lost > len(results) * 0.01:
            raise RuntimeError(f"{len(results) - valid} respuestas inválidas o tráfico adicional en Catálogo "
                               f"(válidas {valid}, contadas por Core {counted}: {delta}). Repetir en aislamiento.")
        times = sorted(row[3] for row in results)
        cpu = {name: (cpu_after[name] - cpu_before[name]) / 1000 for name in cpu_after}
        row = dict(label=label, valid=valid, rate=valid / CACHE_SECONDS, sql=sql, per=sql / counted,
                   hits=delta["requests_hit"], p50=times[len(times) // 2], p95=times[int(len(times) * 0.95)],
                   db_ms=cpu["core-db"], db_per=cpu["core-db"] / counted * 1000)
        show(f"  {label}: {valid} válidas · {row['hits']} desde Redis · {sql} consultas a PostgreSQL")
        return fixture, row

    try:
        off_fixture, off = sample(False)
        hot_fixture, hot = sample(True)
        if off_fixture != hot_fixture or off["per"] <= 0:
            raise RuntimeError("Cambió el Catálogo entre variantes o faltan lecturas SQL de referencia.")
        reduction = (1 - hot["per"] / off["per"]) * 100
        show("")
        show(f"{'':24}{'SIN caché':>12}{'CON caché':>12}")
        show(f"{'Respuestas válidas':24}{off['valid']:>12}{hot['valid']:>12}")
        show(f"{'Respuestas por segundo':24}{off['rate']:>12.1f}{hot['rate']:>12.1f}")
        show(f"{'Servidas desde Redis':24}{off['hits']:>12}{hot['hits']:>12}")
        show(f"{'Consultas a PostgreSQL':24}{off['sql']:>12}{hot['sql']:>12}")
        show(f"{'SQL por respuesta':24}{off['per']:>12.3f}{hot['per']:>12.3f}")
        show(f"{'Latencia p50 (ms)':24}{off['p50']:>12.0f}{hot['p50']:>12.0f}")
        show(f"{'Latencia p95 (ms)':24}{off['p95']:>12.0f}{hot['p95']:>12.0f}")
        show("")
        show(f"PostgreSQL hizo {reduction:.1f}% menos consultas por respuesta · meta ≥50%")
        show("La latencia incluye internet, WAF y Gateway; con un Catálogo pequeño casi no cambia.")
        if reduction < 50:
            raise RuntimeError("Esta muestra quedó por debajo de la meta.")
    finally:
        source = (f"import sys\nsys.path.insert(0, {(deployment.REMOTE + '/infra/cloud')!r})\n"
                  f"import state\ne = state.read_env()\nfor key in {keys!r}: e.pop(key, None)\n"
                  f"e.update({settings!r})\nstate.write_env(e)\n")
        harness.python(nodes, "edge", source)
        deployment.stage_state(nodes)
        nodes.compose("core", "up -d --no-deps --no-build --wait --wait-timeout 180 core")
        show("Configuración inicial del Catálogo restaurada.")


def ssr_request(client):
    request_id, status, body, elapsed = client.get("/")
    rendered = status == 200 and b'<div id="root">' in body
    return request_id, status, rendered, elapsed


def show_ssr(nodes, sample):
    request_id, status, rendered, elapsed = sample
    info = gateway_traces(nodes, {request_id}).get(request_id, {})
    target = info.get("ssrTarget", "sin traza")
    show(f"{request_id}  {info.get('instance', 'sin traza')} → {target}  HTTP {status}  HTML válido={rendered}  {elapsed:.0f} ms")
    return target


def start_primary(nodes, deployment):
    nodes.ssh("app-a", "docker start streaming-local-web-1", timeout=30, label="arrancar Web SSR")
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        if deployment.probe(nodes, "web") == 204:
            return
        time.sleep(1)
    raise RuntimeError("El SSR primario no respondió /readyz con 204.")


def spare_state(nodes):
    command = "docker inspect --format '{{.State.Status}}' streaming-local-web-spare-1"
    return nodes.ssh("app-b", command, timeout=15, label="estado de la reserva").strip()


def return_to_primary(nodes, client, deployment):
    previous = deployment.selected(nodes)
    start_primary(nodes, deployment)
    deployment.select(nodes, "primary")
    sample = ssr_request(client)
    if not sample[2] or show_ssr(nodes, sample) != "primary":
        if previous == "spare":
            deployment.select(nodes, "spare")
        raise RuntimeError("Falta verificar HTML público del SSR primario tras el retorno.")
    if spare_state(nodes) not in {"created", "exited"}:
        nodes.ssh("app-b", "docker stop --time 1 streaming-local-web-spare-1", timeout=20, label="detener la reserva")
    show("Selector primario verificado · reserva detenida.")


@contextmanager
def watcher():
    command = [sys.executable, str(CLOUD / "deploy.py"), "ssr", "--watch", "--key", str(STATE / "operator"),
               "--known-hosts", str(STATE / "known_hosts")]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as process:
        try:
            for line in process.stdout:
                show(line.rstrip())
                if "ssr: watching web" in line:
                    break
            else:
                raise RuntimeError("El controlador terminó antes de empezar el sondeo.")
            yield process
            output, _ = process.communicate(timeout=12)
            if output.strip():
                show(output.rstrip())
            if process.returncode != 0:
                raise RuntimeError(f"El controlador terminó con código {process.returncode}.")
        finally:
            if process.poll() is None:
                process.terminate()


def b3(nodes, client, deployment):
    initial = ssr_request(client)
    spare = spare_state(nodes)
    if not initial[2] or show_ssr(nodes, initial) != "primary" or spare not in {"created", "exited"}:
        raise RuntimeError("Se requiere HTML desde el primario y la reserva detenida. Ejecuta 'primario'.")
    show(f"web-spare en app-b: {spare} (detenido)")

    def fail_primary():
        nodes.ssh("app-a", "docker stop --time 1 streaming-local-web-1", timeout=20, label="inyectar caída SSR")
        return time.monotonic()

    show("SIN controlador de la reserva · deteniendo solo web en app-a")
    try:
        t0 = fail_primary()
        for _ in range(3):
            sample = ssr_request(client)
            show_ssr(nodes, sample)
            if sample[2]:
                raise RuntimeError("La página siguió respondiendo en la condición sin controlador.")
            time.sleep(1)
        show(f"Sin HTML público por al menos {time.monotonic() - t0:.1f} s · reserva detenida")
    finally:
        start_primary(nodes, deployment)

    if not ssr_request(client)[2]:
        raise RuntimeError("El primario todavía no renderiza por la entrada pública.")
    show("CON controlador de la reserva · misma caída de web")
    with watcher():
        t0 = fail_primary()
        first_failure = None
        deadline = t0 + 60
        while time.monotonic() < deadline:
            sample = ssr_request(client)
            observed = time.monotonic()
            if not sample[2] and first_failure is None:
                first_failure = observed
                show_ssr(nodes, sample)
            if sample[2] and observed <= deadline and show_ssr(nodes, sample) == "spare":
                show(f"HTML desde la reserva en {observed - t0:.1f} s desde el stop confirmado.")
                if first_failure is not None:
                    show(f"Primer fallo HTTP observado → HTML válido: {observed - first_failure:.1f} s (meta ≤60 s).")
                else:
                    show("El sondeo HTTP no alcanzó a observar la interrupción.")
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("No se observó HTML de la reserva dentro de 60 s. Ejecuta 'primario' para recuperar.")
    show("Reserva activa. Muestra el navegador y luego ejecuta 'primario'.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("reparto", "a1", "a2", "b3", "primario"))
    args = parser.parse_args()
    needed = [CLOUD / "deploy.py", STATE / "operator"]
    # The Terraform state or the inventory rebuilt by infra/cloud/recover_operator.py.
    if not (STATE / "outputs.json").is_file():
        needed.append(CLOUD / "terraform/terraform.tfstate")
    missing = [str(path.relative_to(ROOT)) for path in needed if not path.is_file()]
    if missing:
        parser.error("Usa el checkout del operador con estos archivos: " + ", ".join(missing))
    sys.path.insert(0, str(CLOUD))
    sys.path.insert(0, str(HERE))
    import deploy
    import run

    nodes = deploy.Nodes(str(STATE / "operator"), str(STATE / "known_hosts"))
    client = PublicClient(nodes)
    if args.action == "reparto":
        reparto(nodes, client, {"gateway", "gateway-2"})
    elif args.action == "a1":
        try:
            show("SIN balanceo entre réplicas · un Gateway")
            run.replicas(nodes, 1)
            reparto(nodes, client, {"gateway"})
        finally:
            run.replicas(nodes, 2)
        show("CON balanceo round robin · dos Gateways")
        reparto(nodes, client, {"gateway", "gateway-2"})
    elif args.action == "a2":
        cache(nodes, client, run, deploy)
    elif args.action == "b3":
        b3(nodes, client, deploy)
    else:
        return_to_primary(nodes, client, deploy)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.SubprocessError, OSError) as error:
        sys.exit(str(error))
