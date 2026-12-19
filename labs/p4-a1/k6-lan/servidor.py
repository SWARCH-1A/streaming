"""Launch the committed Vault TV profile for A1 in its own Docker project."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import time


SHA = "94422891b3e72551b285f29e2c3c8363b5875cbd"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init", "build", "lan", "up", "status", "salud", "down", "ca"))
    parser.add_argument("--sha", default=SHA, help="SHA completo del candidato")
    parser.add_argument("--estado", type=Path)
    parser.add_argument("--replicas", type=int, choices=(1, 2), default=2)
    parser.add_argument("--host", help="IPv4 privada para lan")
    parser.add_argument("--loopback", action="store_true")
    args = parser.parse_args()
    args.sha = args.sha.lower()
    if not re.fullmatch(r"[0-9a-f]{40}", args.sha):
        parser.error("--sha requiere un commit completo.")
    checkout = Path.cwd().resolve()
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    if revision != args.sha or subprocess.check_output(["git", "status", "--porcelain"], text=True).strip():
        raise SystemExit(f"Usa un checkout limpio en {args.sha}.")
    default_state = Path.home() / ".local/state" / f"p4-a1-lan-{args.sha[:7]}"
    sandbox = (args.estado or default_state).resolve()
    project = sandbox.name
    if not re.fullmatch(r"p4-a1-[a-z0-9-]{5,40}", project):
        raise SystemExit("El nombre de la carpeta de estado debe comenzar por p4-a1-.")
    if args.action == "init":
        sandbox.mkdir(parents=True, exist_ok=True, mode=0o700)
    state = sandbox / "state"
    owner_file = state / "owner.json"
    owner = {"project": project, "root": str(checkout)}
    if owner_file.is_file():
        if json.loads(owner_file.read_text()) != owner:
            raise SystemExit("El estado pertenece a otro checkout.")
    elif args.action == "init":
        # A new state must never adopt a project with existing data.
        label = "label=com.docker.compose.project=" + project
        for tail in (["ps", "-aq"], ["volume", "ls", "-q"], ["network", "ls", "-q"]):
            if subprocess.check_output(["docker", *tail, "--filter", label], text=True).strip():
                raise SystemExit(f"Ya existen recursos Docker del proyecto {project}.")
    else:
        raise SystemExit("Ejecuta init primero.")

    for key in ("COMPOSE_PROFILES", "LOCAL_PUBLIC_HOST", "LOCAL_SUBNET", "LOCAL_EDGE_SUBNET",
                "LOCAL_INGRESS_SUBNET", "P1_STATE", "GATEWAY_WEB_URL"):
        os.environ.pop(key, None)
    os.environ.update(P1_PROFILE="local", CATALOG_CACHE_ENABLED="false", CATALOG_METRICS_ENABLED="false")
    launcher = runpy.run_path(str(checkout / "infra/p1/manage.py"))["main"].__globals__
    launcher.update(PROJECT=project, HERE=sandbox, STATE=state)
    command = launcher["command"]
    overrides = sandbox / "imagenes.yaml"
    original_run = launcher["run"]

    def isolated_run(argv, **kwargs):
        if argv[:2] == ["docker", "compose"] and overrides.is_file():
            end = max(index for index, arg in enumerate(argv) if arg == "-f") + 2
            argv = [*argv[:end], "-f", str(overrides), *argv[end:]]
        return original_run(argv, **kwargs)

    launcher["run"] = isolated_run

    def dev(*argv):
        sys.argv = ["infra/local/dev.py", *argv]
        launcher["main"]()

    if args.action == "init":
        dev("init")
        if not overrides.is_file():
            services = json.loads(command(launcher["environment"](), "--profile", "tools",
                                          "config", "--format", "json"))["services"]
            images = {service["image"]: f"{project}-{name}" for name, service in services.items()
                      if "build" in service and service.get("image")}
            assert images and all(services[name]["image"] in images for name in ("core", "gateway", "web"))
            overrides.write_text("services:\n" + "\n".join(
                f"  {name}:\n    image: {images[service['image']]}"
                for name, service in services.items() if service.get("image") in images
            ) + '\n  mailpit:\n    ports: !override ["127.0.0.1:38025:8025"]\n', encoding="utf-8")
        print(f"Proyecto {project}. Mailpit en loopback 38025.")
    elif args.action == "lan":
        if bool(args.host) == args.loopback:
            parser.error("Usa --host IPv4 o --loopback.")
        dev("lan", "--loopback") if args.loopback else dev("lan", "--host", args.host, "--address", args.host)
    elif args.action == "up":
        if not overrides.is_file():
            raise SystemExit("Falta la configuración de imágenes. Ejecuta init y build.")
        dev("up", "--gateway-replicas", str(args.replicas), "--service-discovery")

    elif args.action == "salud":
        probe = """const { readFileSync } = await import('node:fs');
const token = readFileSync('/run/secrets/consul-ssr.token', 'utf8').trim();
const response = await fetch('https://consul:8501/v1/health/service/gateway-api?passing=true',
  { headers: { 'X-Consul-Token': token }, signal: AbortSignal.timeout(2500) });
if (!response.ok) throw Error('Consul HTTP ' + response.status);
console.log(JSON.stringify((await response.json()).map(entry => entry.Service.Address).sort()));"""
        expected = ["gateway"] if args.replicas == 1 else ["gateway", "gateway-2"]
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            result = command(launcher["environment"](), "exec", "-T", "web", "node",
                             "--input-type=module", "-e", probe, discovery=True, timeout=8)
            actual = json.loads(result)
            if actual == expected:
                print("Gateways saludables en Consul:", ", ".join(actual))
                break
            time.sleep(1)
        else:
            raise SystemExit("Consul no confirmó la topología solicitada: " + ", ".join(actual))

    elif args.action == "ca":
        public = state / "ca.crt"
        print(launcher["environment"]()["WEB_ORIGIN"])
        print(public)
        print(hashlib.sha256(public.read_bytes()).hexdigest())
    else:
        dev(args.action)


if __name__ == "__main__":
    main()

