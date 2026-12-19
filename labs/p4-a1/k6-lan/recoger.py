"""Recoge evidencia por ID desde el anfitrión de Vault TV."""
import argparse
import csv
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import subprocess
from statistics import median

PROJECT = "p4-a1-lan-9442289"
CORE = re.compile(
    r"event=http_request component=core requestId=([\w.-]+)"
    r" method=POST route=/api/discovery/graphql status=(\d{3})\b"
)

def command(*args):
    return subprocess.check_output(args, text=True, encoding="utf-8", errors="replace", stderr=subprocess.STDOUT)

def containers(service, project=PROJECT):
    return command("docker", "ps", "-q", "--filter", "label=com.docker.compose.project=" + project,
                   "--filter", "label=com.docker.compose.service=" + service).split()

def logs(container, since):
    return command("docker", "logs", "--since", since, container).splitlines()

def parse_json(line):
    try:
        value = json.loads(line)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}

def correlate(case, core_lines, gateway_lines):
    prefix = case["id"] + "-"
    core = {}
    for line in core_lines:
        match = CORE.search(line)
        if match and match[1].startswith(prefix):
            core.setdefault(match[1], []).append(int(match[2]))
    routes = {}
    for name, lines in gateway_lines.items():
        ids = set()
        for line in lines:
            if prefix not in line:
                continue
            row = parse_json(line)
            request_id = row.get("requestId", "")
            if (row.get("event") == "gateway_request" and row.get("route") == "explore"
                    and row.get("origin") == "edge" and row.get("method") == "GET"
                    and row.get("instance") == name and isinstance(request_id, str)
                    and request_id.startswith(prefix)):
                ids.add(request_id)
        routes[name] = ids
    partial = {row["id"]: row["seccion"] for row in case["parciales"] if row["id"].startswith(prefix)}
    matches = sorted(key for key, section in partial.items()
                     if section == "discovery" and 429 in core.get(key, []))
    unresolved = sorted(key for key, section in partial.items()
                        if section == "discovery" and 429 not in core.get(key, []))
    m = case["metricas"]
    accepted = set().union(*routes.values())
    error_rate = (m["solicitudes"] - m["completas"]) / m["solicitudes"] if m["solicitudes"] else None
    eligible = (error_rate is not None and error_rate < .01 and m["p95_ms"] is not None
                and m["p95_ms"] <= 500 and m["descartadas"] == 0
                and m["solicitudes"] == sum(len(s) for s in routes.values()) == len(accepted))
    row = {
        "id": case["id"], "sha": case["sha"], "replicas": case["replicas"],
        "origen": case["origen"], "huella_ca": case["huella_ca"],
        "fixture_sha256": case["fixture_sha256"], "k6": case["k6"], "ventana_s": case["ventana_s"],
        "inicio_utc": case["inicio_utc"], "fin_utc": case["fin_utc"],
        "repeticion": case["repeticion"], "tasa": case["tasa_ofrecida"],
        "ofrecidas": case["tasa_ofrecida"] * case["ventana_s"],
        "solicitudes": m["solicitudes"], "completas": m["completas"], "parciales": m["parciales"],
        "completas_por_s": round(m["completas"] / case["ventana_s"], 4),
        "p95_ms": m["p95_ms"], "error_pct": round(100 * error_rate, 4) if error_rate is not None else None,
        "descartadas": m["descartadas"], "http_429_externo": m["http_429_externo"],
        "gateway": len(routes["gateway"]), "gateway_2": len(routes.get("gateway-2", [])),
        "gateway_pct": round(100 * len(routes["gateway"]) / len(accepted), 2) if accepted else None,
        "discovery_429_ids": sum(429 in statuses for statuses in core.values()),
        "discovery_parciales_correlacionadas": len(matches),
        "discovery_parciales_sin_429": len(unresolved),
        "parciales_sin_id": m["parciales"] - len(partial),
        "cumple": eligible,
    }
    return {"fila": row, "ids_correlacionados": matches, "ids_sin_429": unresolved}

def compare(rows):
    signatures = {tuple(row[key] for key in ("sha", "origen", "huella_ca", "fixture_sha256", "k6", "ventana_s"))
                  for row in rows}
    if len(signatures) != 1:
        return {"estado": "serie_mixta", "detalle": "Se requiere el mismo SHA, origen, CA, fixture, k6 y duración."}
    qualified = {}
    for topology in (1, 2):
        levels = []
        for rate in sorted({row["tasa"] for row in rows}):
            run = [row for row in rows if row["replicas"] == topology and row["tasa"] == rate]
            if len(run) != 3 or {row["repeticion"] for row in run} != {1, 2, 3} or not all(row["cumple"] for row in run):
                continue
            capacity = [row["completas_por_s"] for row in run]
            levels.append(dict(tasa=rate, mediana=median(capacity), rango=[min(capacity), max(capacity)],
                               p95_ms_mediana=median(row["p95_ms"] for row in run)))
        qualified[topology] = levels
    result = {"estado": "faltan_series_validas", "niveles_validos": qualified, "meta_pct": 15}
    if qualified[1] and qualified[2]:
        before = max(qualified[1], key=lambda row: row["mediana"])
        after = max(qualified[2], key=lambda row: row["mediana"])
        pct = 100 * (after["mediana"] / before["mediana"] - 1)
        result.update(estado="comparable", una_replica=before, dos_replicas=after,
                      diferencia_pct=round(pct, 4), cumple_meta=pct >= 15)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("resultados", type=Path)
    parser.add_argument("--replicas", type=int, choices=(1, 2), required=True)
    parser.add_argument("--sha", required=True, help="SHA desplegado en PC1")
    parser.add_argument("--proyecto")
    args = parser.parse_args()
    args.proyecto = args.proyecto or f"p4-a1-lan-{args.sha[:7].lower()}"
    deployed = command("git", "rev-parse", "HEAD").strip().lower()
    if deployed != args.sha.lower():
        raise SystemExit("Ejecuta el recolector en el checkout del SHA desplegado.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", args.proyecto):
        raise SystemExit("Nombre de proyecto Docker inválido.")

    batch = []
    for path in sorted(args.resultados.glob("a1k6-*.json")):
        if path.name.endswith(".pc1.json"):
            continue
        case = json.loads(path.read_text(encoding="utf-8-sig"))
        evidence = path.with_suffix(".pc1.json")
        if case["replicas"] != args.replicas or evidence.exists():
            continue
        if case["sha"] != args.sha.lower():
            raise SystemExit("El SHA de PC2 difiere del SHA desplegado: " + path.name)
        batch.append((case, evidence))
    if not batch:
        raise SystemExit("No hay resultados nuevos para la topología seleccionada.")

    names = ["gateway"] + (["gateway-2"] if args.replicas == 2 else [])
    if args.replicas == 1 and containers("gateway-2", args.proyecto):
        raise SystemExit("La segunda réplica está activa. Recolecta con la topología que se midió.")
    ids = {}
    for name in ["core", *names]:
        found = containers(name, args.proyecto)
        if len(found) != 1:
            raise SystemExit(f"Se esperaba un contenedor activo de {name}.")
        ids[name] = found[0]
    start = min(datetime.fromisoformat(case["inicio_utc"].replace("Z", "+00:00")) for case, _ in batch)
    since = (start - timedelta(minutes=3)).isoformat(timespec="seconds")
    core_lines = logs(ids["core"], since)
    gateway_lines = {name: logs(ids[name], since) for name in names}
    for case, evidence in batch:
        collected = correlate(case, core_lines, gateway_lines)
        evidence.write_text(json.dumps(collected, indent=2) + "\n", encoding="utf-8")

    rows = [json.loads(path.read_text(encoding="utf-8"))["fila"]
            for path in sorted(args.resultados.glob("a1k6-*.pc1.json"))]
    summary = args.resultados / "resumen.csv"
    with summary.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    comparison = args.resultados / "comparacion.json"
    comparison.write_text(json.dumps(compare(rows), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(summary)
    print(comparison)

if __name__ == "__main__":
    main()
