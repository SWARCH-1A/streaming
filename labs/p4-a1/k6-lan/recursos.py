"""Muestra recursos del perfil A1 y escribe una fila por servicio y marca UTC."""
import argparse
import csv
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import time

from recoger import PROJECT, containers


SERVICES = ("waf", "proxy", "gateway", "gateway-2", "core", "core-db", "vod", "vod-db", "live", "web", "consul")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("salida", type=Path)
    parser.add_argument("--proyecto", default=PROJECT)
    args = parser.parse_args()
    selected = {container[:12]: service for service in SERVICES for container in containers(service, args.proyecto)}
    if not {"waf", "proxy", "gateway", "core", "core-db", "vod"} <= set(selected.values()):
        raise SystemExit("Arranca el perfil antes de muestrear.")
    args.salida.parent.mkdir(parents=True, exist_ok=True)
    print(f"Muestreando en {args.salida}. Usa Ctrl+C para terminar.", flush=True)
    with args.salida.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("utc", "service", "cpu", "memory"))
        try:
            while True:
                values = subprocess.check_output(["docker", "stats", "--no-stream", "--format",
                                                  "{{.ID}}|{{.CPUPerc}}|{{.MemUsage}}", *selected], text=True, timeout=20)
                stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
                for line in values.splitlines():
                    container, cpu, memory = line.split("|")
                    writer.writerow((stamp, selected[container[:12]], cpu, memory))
                stream.flush()
                time.sleep(5)
        except KeyboardInterrupt:
            print(f"Guardado en {args.salida}")


if __name__ == "__main__":
    main()

