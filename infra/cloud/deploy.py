#!/usr/bin/env python3
"""Deploy Vault TV on the P4 EC2 nodes created by infra/cloud/terraform (see infra/cloud/README.md).

Runs on the operator machine and reaches every node by SSH. Stages, in order:
  sync      check out the same commit on every node and copy infra/cloud
  swarm     join the nodes in one Docker Swarm (control plane for the overlay networks)
  init      on the manager: dev.py init, then cloud certificates and public origin
  networks  create the attachable overlay networks used by compose.cloud.yaml
  state     copy the private state directory from the manager to the other nodes
  build     build, on each node, the images of the services it runs
  up        start the services in dependency waves
  check     verify HTTPS through the WAF and print the access data
  all       every stage
Secrets never leave the nodes except the private state copied between them over SSH.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shlex
import ssl
import subprocess
import sys
import time
import urllib.request

HERE = Path(__file__).resolve().parent
REMOTE = "/opt/vault/streaming"
STATE = f"{REMOTE}/infra/p1/.state-local"
PROJECT = "streaming-local"
FILES = ["compose.yaml", "infra/broker/compose.yaml", "infra/audit/compose.yaml",
         "infra/local/compose.service-discovery.yaml", "infra/cloud/compose.cloud.yaml"]
INTERNAL = {"gateway-ingress", "presentation", "core-data", "catalog-cache-data", "chat-cache", "chat-data",
            "streaming-data", "notifications-data", "vod-data", "vod-storage", "broker-cluster", "messaging",
            "audit-messaging", "waf-messaging", "audit-data", "audit-query", "discovery"}
PUBLIC = {"default", "media", "smtp", "edge"}
# Networks whose addresses the local profile fixes (trusted proxies, WAF, Gateways).
ADDRESSED = {"default": ("LOCAL_SUBNET", "LOCAL_DYNAMIC_RANGE"),
             "gateway-ingress": ("LOCAL_INGRESS_SUBNET", "LOCAL_INGRESS_DYNAMIC_RANGE"),
             "edge": ("LOCAL_EDGE_SUBNET", None)}
ONE_SHOT = {"minio-init", "discovery-provision"}
OPTIONAL = {"web-spare"}  # B3 cold spare: created stopped, started by its exercise
WAVES = [
    ["core-db", "catalog-cache", "chat-db", "chat-pg", "live-db", "notifications-db", "vod-db", "minio", "audit-db",
     "broker-1", "broker-2", "broker-3", "consul", "mailpit"],
    ["@broker-reconcile", "broker-lb", "minio-init", "discovery-provision"],
    ["core", "live", "media-server", "chat", "vod", "notifications", "audit", "@audit-upgrade"],
    ["media-recorder", "waf-relay", "gateway", "gateway-2"],
    ["web", "discovery-registrar", "proxy", "waf", "web-spare"],
]


def load():
    topology = json.loads((HERE / "topology.json").read_text())
    out = subprocess.run(["terraform", "output", "-json", "nodes"], cwd=HERE / "terraform",
                         capture_output=True, text=True, check=True).stdout
    inventory = json.loads(out)
    placement = {svc: node for node, spec in topology["nodes"].items() for svc in spec["services"]}
    return topology, inventory, placement


class Nodes:
    def __init__(self, key: str, known_hosts: str):
        self.topology, self.inventory, self.placement = load()
        self.manager = self.topology["manager"]
        self.base = ["ssh", "-i", key, "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={known_hosts}",
                     "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=30", "-o", "LogLevel=ERROR"]

    def ssh(self, node: str, command: str, *, check=True, timeout=1800, stdin=None) -> str:
        target = "ubuntu@" + self.inventory[node]["public_ip"]
        result = subprocess.run([*self.base, target, command], input=stdin, capture_output=True,
                                timeout=timeout, text=stdin is None or isinstance(stdin, str))
        out = result.stdout if isinstance(result.stdout, str) else result.stdout.decode(errors="replace")
        err = result.stderr if isinstance(result.stderr, str) else result.stderr.decode(errors="replace")
        if check and result.returncode:
            raise RuntimeError(f"[{node}] exit {result.returncode}: {command[:120]}\n{(out + err)[-3000:]}")
        return out

    def each(self, function, nodes=None):
        nodes = list(nodes or self.inventory)
        with ThreadPoolExecutor(len(nodes)) as pool:
            results = dict(zip(nodes, pool.map(function, nodes)))
        return results

    def compose(self, node: str, args: str, *, timeout=1800, check=True) -> str:
        files = " ".join(f"-f {f}" for f in FILES)
        cmd = (f"cd {REMOTE} && set -a && . {STATE}/environment.env && set +a && "
               f"WEB_CERT_SHA256=$(sha256sum {STATE}/web.crt | cut -d' ' -f1) "
               f"GATEWAY_EDGE_CONFIG_SHA256=$(sha256sum {STATE}/Caddyfile | cut -d' ' -f1) "
               f"BROKER_DEFINITIONS_SHA256=$(sha256sum {STATE}/broker-definitions.json | cut -d' ' -f1) "
               f"docker compose --env-file {STATE}/environment.env -p {PROJECT} {files} {args}")
        return self.ssh(node, cmd, timeout=timeout, check=check)


def log(message: str):
    print(time.strftime("%H:%M:%S"), message, flush=True)


def stage_sync(n: Nodes, ref: str):
    archive = subprocess.run(["tar", "-C", str(HERE), "--exclude", "terraform", "-czf", "-", "."],
                             capture_output=True, check=True).stdout

    def sync(node):
        n.ssh(node, f"cd {REMOTE} && git fetch -q origin {shlex.quote(ref)} && git checkout -q --detach FETCH_HEAD "
                    f"&& mkdir -p infra/cloud && tar -C infra/cloud -xzf - && git rev-parse --short HEAD", stdin=archive)
        return n.ssh(node, f"git -C {REMOTE} rev-parse --short HEAD").strip()
    shas = n.each(sync)
    if len(set(shas.values())) != 1:
        raise RuntimeError(f"Nodes differ: {shas}")
    log(f"sync: every node at {next(iter(shas.values()))} ({ref})")


def stage_swarm(n: Nodes):
    manager_ip = n.inventory[n.manager]["private_ip"]
    state = n.ssh(n.manager, "docker info --format '{{.Swarm.LocalNodeState}}'").strip()
    if state != "active":
        n.ssh(n.manager, f"docker swarm init --advertise-addr {manager_ip}")
    token = n.ssh(n.manager, "docker swarm join-token -q worker").strip()

    def join(node):
        if node == n.manager:
            return "manager"
        if n.ssh(node, "docker info --format '{{.Swarm.LocalNodeState}}'").strip() != "active":
            n.ssh(node, f"docker swarm join --token {token} --advertise-addr {n.inventory[node]['private_ip']} {manager_ip}:2377")
        return "worker"
    n.each(join)
    nodes = n.ssh(n.manager, "docker node ls --format '{{.Hostname}} {{.Status}}'").split("\n")
    log(f"swarm: {len([x for x in nodes if 'Ready' in x])} nodes ready")


def stage_init(n: Nodes):
    edge, media = n.inventory[n.manager], n.inventory[next(k for k, v in n.topology["nodes"].items() if 11938 in v["public_ports"])]
    n.ssh(n.manager, f"cd {REMOTE} && (test -f {STATE}/environment.env || python3 infra/local/dev.py init)", timeout=900)
    out = n.ssh(n.manager, f"cd {REMOTE} && python3 infra/cloud/state.py prepare --edge-host {edge['public_dns']} "
                           f"--edge-ip {edge['public_ip']} --media-host {media['public_dns']} --media-ip {media['public_ip']}")
    log("init: " + out.strip())


def stage_networks(n: Nodes):
    env = dict(line.split("=", 1) for line in n.ssh(n.manager, f"cat {STATE}/environment.env").splitlines() if "=" in line)
    existing = set(n.ssh(n.manager, "docker network ls --format '{{.Name}}'").split())
    for name in sorted(INTERNAL | PUBLIC):
        full = f"vault_{name}"
        if full in existing:
            continue
        options = ["-d overlay", "--attachable"]
        if name in INTERNAL:
            options.append("--internal")
        if name in ADDRESSED:
            subnet, ip_range = ADDRESSED[name]
            options.append(f"--subnet {env[subnet]}")
            if ip_range:
                options.append(f"--ip-range {env[ip_range]}")
        n.ssh(n.manager, f"docker network create {' '.join(options)} {full}")
    log(f"networks: {len(INTERNAL | PUBLIC)} overlay networks present")


def stage_state(n: Nodes):
    blob = n.ssh(n.manager, f"sudo tar -C {REMOTE}/infra/p1 -czf - .state-local | base64 -w0")

    def copy(node):
        if node != n.manager:
            n.ssh(node, f"base64 -d | sudo tar -C {REMOTE}/infra/p1 -xzpf -", stdin=blob)
        return True
    n.each(copy)
    log("state: private state copied to every node")


def images_needed(n: Nodes):
    """Map each node to the services it must build (owners of the images its services run)."""
    model = json.loads(n.compose(n.manager, "--profile cold-spare config --format json"))
    services = model["services"]
    builder = {spec["image"]: name for name, spec in services.items() if "build" in spec and "image" in spec}
    plan = {}
    for node, spec in n.topology["nodes"].items():
        wanted = set()
        for svc in spec["services"]:
            image = services.get(svc, {}).get("image")
            if image in builder:
                wanted.add(builder[image])
        plan[node] = sorted(wanted)
    return plan


def stage_build(n: Nodes):
    plan = images_needed(n)

    def build(node):
        if not plan[node]:
            return "nothing to build"
        start = time.monotonic()
        n.compose(node, "--profile cold-spare build " + " ".join(plan[node]), timeout=5400)
        return f"{' '.join(plan[node])} in {int(time.monotonic() - start)} s"
    for node, result in n.each(build).items():
        log(f"build {node}: {result}")


def anchor_networks(n: Nodes):
    """A Swarm worker only resolves an attachable overlay once it has a local endpoint on it, so a
    container that joins several networks fails on the second one. Keep one idle anchor per network
    and node; each anchor joins a single network, so no extra container bridges two segments."""
    model = json.loads(n.compose(n.manager, "--profile cold-spare config --format json"))

    def anchor(node):
        if node == n.manager:
            return 0  # the manager resolves every network; an anchor there could take a fixed edge address
        wanted = set()
        for svc in n.topology["nodes"][node]["services"]:
            wanted |= set((model["services"][svc].get("networks") or {}).keys())
        names = {model["networks"][key]["name"] for key in wanted}
        present = set(n.ssh(node, "docker ps -a --filter label=vault.anchor --format '{{.Names}}'").split())
        for name in sorted(names):
            if f"anchor-{name}" not in present:
                n.ssh(node, f"docker run -d --name anchor-{name} --label vault.anchor=1 --restart unless-stopped "
                            f"--network {name} --network-alias anchor-{node}-{name} busybox:1.37 sleep infinity", timeout=300)
        return len(names)
    for node, count in n.each(anchor).items():
        log(f"up: {node} anchored on {count} networks")


def stage_up(n: Nodes):
    anchor_networks(n)
    for number, wave in enumerate(WAVES, 1):
        groups: dict[str, list[str]] = {}
        for item in wave:
            if item == "@broker-reconcile":
                out = n.ssh(n.placement["broker-1"], f"cd {REMOTE} && python3 infra/cloud/state.py broker-reconcile", timeout=600)
                log("up: " + out.strip())
                continue
            if item == "@audit-upgrade":
                continue
            groups.setdefault(n.placement[item], []).append(item)

        def start(node):
            services = groups[node]
            regular = [s for s in services if s not in ONE_SHOT | OPTIONAL]
            if regular:
                n.compose(node, "up -d --no-deps --no-build --wait --wait-timeout 300 " + " ".join(regular), timeout=900)
            for svc in services:
                if svc in ONE_SHOT:
                    n.compose(node, f"up -d --no-deps --no-build {svc}", timeout=600)
                    cid = n.compose(node, f"ps -a -q {svc}").strip()
                    code = n.ssh(node, f"docker wait {cid}", timeout=600).strip()
                    if code != "0":
                        raise RuntimeError(f"{svc} exited {code}: " + n.ssh(node, f"docker logs --tail 40 {cid} 2>&1"))
                elif svc in OPTIONAL:
                    n.compose(node, f"--profile cold-spare up --no-deps --no-build --no-start {svc}", timeout=600)
            return ", ".join(services)
        if groups:
            for node, result in n.each(start, groups).items():
                log(f"up wave {number} {node}: {result}")
        if "@audit-upgrade" in wave:
            out = n.ssh(n.placement["audit-db"], f"cd {REMOTE} && python3 infra/cloud/state.py audit-upgrade")
            log("up: " + out.strip())


def stage_check(n: Nodes, ca_out: Path):
    ca = n.ssh(n.manager, f"cat {STATE}/ca.crt")
    ca_out.parent.mkdir(parents=True, exist_ok=True)
    ca_out.write_text(ca)
    origin = dict(line.split("=", 1) for line in n.ssh(n.manager, f"cat {STATE}/environment.env").splitlines()
                  if line.startswith(("WEB_ORIGIN=", "CLOUD_MEDIA_HOST=", "P1_RTMPS_PORT=")))
    context = ssl.create_default_context(cafile=str(ca_out))
    # The local CA predates Python 3.13 strict X.509 checks (no keyUsage); browsers and curl accept it.
    context.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context))
    deadline = time.monotonic() + 180
    while True:
        try:
            with opener.open(origin["WEB_ORIGIN"] + "/api/taxonomy", timeout=10) as response:
                assert "categories" in json.load(response)
            request = urllib.request.Request(origin["WEB_ORIGIN"] + "/", headers={"Accept": "text/html"})
            with opener.open(request, timeout=10) as response:
                assert '<div id="root">' in response.read().decode()
            break
        except Exception as exc:  # noqa: BLE001 - report the last failure after the deadline
            if time.monotonic() > deadline:
                raise RuntimeError(f"HTTPS check failed: {exc}") from exc
            time.sleep(5)
    sha = n.ssh(n.manager, f"git -C {REMOTE} rev-parse HEAD").strip()
    log(f"check: ready {origin['WEB_ORIGIN']} (CA: {ca_out})")
    log(f"check: RTMPS rtmps://{origin['CLOUD_MEDIA_HOST']}:{origin['P1_RTMPS_PORT']}/live · commit {sha}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("stage", choices=("sync", "swarm", "init", "networks", "state", "build", "up", "check", "all"))
    parser.add_argument("--ref", default="develop", help="branch, tag or commit to deploy (default: develop)")
    parser.add_argument("--key", default=os.path.expanduser("~/.ssh/vault-tv-p4"))
    parser.add_argument("--known-hosts", default=os.path.expanduser("~/.ssh/vault-tv-p4.known_hosts"))
    parser.add_argument("--ca-out", default=os.path.expanduser("~/vault-tv-p4/ca.crt"))
    args = parser.parse_args()
    n = Nodes(args.key, args.known_hosts)
    stages = ["sync", "swarm", "init", "networks", "state", "build", "up", "check"] if args.stage == "all" else [args.stage]
    for stage in stages:
        if stage == "sync":
            stage_sync(n, args.ref)
        elif stage == "check":
            stage_check(n, Path(args.ca_out))
        else:
            globals()[f"stage_{stage}"](n)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        sys.exit(str(error))
