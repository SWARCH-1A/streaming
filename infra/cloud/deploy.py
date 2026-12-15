#!/usr/bin/env python3
"""Deploy Vault TV on the P4 EC2 nodes created by infra/cloud/terraform (see infra/cloud/README.md).

Runs on the operator machine and reaches every node by SSH. Stages, in order:
  sync      wait for the node bootstrap, check out the same commit everywhere and copy infra/cloud
  swarm     join the nodes in one Docker Swarm (control plane for the overlay networks)
  init      on the manager: dev.py init, then cloud certificates, B3 selector and public origin
  networks  create the attachable overlay networks used by compose.cloud.yaml
  state     give each worker only the private files its own services mount
  build     build, on each node, the images of the services it runs
  up        start the services in dependency waves
  check     verify HTTPS through the WAF and print the access data
  all       every stage
Operations (B3, ADR-035): `ssr --to spare|primary` switches the SSR used by both Gateways under the
operator's supervision; `ssr --watch` probes the primary and activates the reserve after two failures.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import copy
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import ssl
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request

HERE = Path(__file__).resolve().parent
REMOTE = "/opt/vault/streaming"
STATE_PARENT = f"{REMOTE}/infra/p1"
STATE = f"{STATE_PARENT}/.state-local"
PROJECT = "streaming-local"
FILES = ["compose.yaml", "infra/broker/compose.yaml", "infra/audit/compose.yaml",
         "infra/local/compose.service-discovery.yaml", "infra/local/compose.ssr-cold-spare.yaml",
         "infra/cloud/compose.cloud.yaml", "infra/cloud/compose.media-pool.yaml"]
INTERNAL = {"gateway-ingress", "presentation", "core-data", "catalog-cache-data", "chat-cache", "chat-data",
            "streaming-data", "notifications-data", "vod-data", "vod-storage", "broker-cluster", "messaging",
            "audit-messaging", "waf-messaging", "audit-data", "audit-query", "discovery"}
PUBLIC = {"default", "media", "smtp", "edge"}
# Networks whose addresses the local profile fixes (trusted proxies, WAF, Gateways).
ADDRESSED = {"default": ("LOCAL_SUBNET", "LOCAL_DYNAMIC_RANGE"),
             "gateway-ingress": ("LOCAL_INGRESS_SUBNET", "LOCAL_INGRESS_DYNAMIC_RANGE"),
             "edge": ("LOCAL_EDGE_SUBNET", None)}
ONE_SHOT = {"minio-init", "discovery-provision"}
OPTIONAL = {"web-spare"}  # B3 cold spare: created stopped, started by `ssr`
WAVES = [
    ["core-db", "catalog-cache", "chat-db", "chat-pg", "live-db", "notifications-db", "vod-db", "minio", "audit-db",
     "broker-1", "broker-2", "broker-3", "consul", "mailpit"],
    ["@broker-reconcile", "broker-lb", "minio-init", "discovery-provision"],
    ["core", "live", "media-server", "media-origin-1", "media-ingress", "chat", "vod", "notifications", "audit", "@audit-upgrade"],
    ["media-recorder", "media-router", "waf-relay", "gateway", "gateway-2"],
    ["web", "discovery-registrar", "proxy", "proxy-mobile", "waf", "web-spare"],
]
LABEL_FILES = {"WEB_CERT_SHA256": "web.crt", "GATEWAY_EDGE_CONFIG_SHA256": "Caddyfile",
               "MOBILE_EDGE_CONFIG_SHA256": "Caddyfile.mobile", "BROKER_DEFINITIONS_SHA256": "broker-definitions.json",
               "CLOUD_PUBLIC_CERT_SHA256": "public.crt", "CLOUD_MEDIA_CERT_SHA256": "media-public.crt"}
ACCESS_LOCK = threading.Lock()
ACCESS_REFRESHED_AT = 0
# Variables treated as credentials whatever their length; long values of any other name are treated alike.
SECRET_NAME = re.compile(r"PASSWORD|TOKEN|SECRET|KEY|COOKIE|HMAC|CREDENTIAL|ACCESS|USER")
UNUSED = "/unused-on-this-node"  # absolute, so Compose never reads it as a named volume
AWS = shutil.which("aws") or str(Path.home() / ".local/bin/aws")
TERRAFORM = shutil.which("terraform") or str(HERE / ".state/bin/terraform")


def terraform_output(name):
    # A checkout without the Terraform state reads the inventory rebuilt by recover_operator.py.
    recovered = HERE / ".state/outputs.json"
    if not (HERE / "terraform/terraform.tfstate").is_file() and recovered.is_file():
        return json.loads(recovered.read_text())[name]
    env = os.environ.copy()
    if (HERE / ".state/terraform-data").is_dir():
        env.setdefault("TF_DATA_DIR", str(HERE / ".state/terraform-data"))
    out = subprocess.run([TERRAFORM, "output", "-json", name], cwd=HERE / "terraform",
                         capture_output=True, text=True, check=True, env=env).stdout
    return json.loads(out)


class NodeUnavailable(RuntimeError):
    """The node is not running or cannot be reached."""


def load(allow_down=False):
    topology = json.loads((HERE / "topology.json").read_text())
    placement = validate_topology(topology)
    inventory = terraform_output("nodes")
    if not inventory:
        raise RuntimeError("No nodes: run terraform apply with nodes_enabled = true first")
    if set(inventory) != set(topology["nodes"]):
        raise RuntimeError("Terraform inventory differs from topology.json; complete the reviewed apply before deployment")
    # Nodes without an Elastic IP get a new public address after a stop/start: always ask EC2, never the state.
    aws = terraform_output("aws")
    result = subprocess.run([AWS, "ec2", "describe-instances", "--profile", aws["profile"], "--region", aws["region"],
                             "--instance-ids", *[node["id"] for node in inventory.values()], "--query",
                             "Reservations[].Instances[].[InstanceId,PublicIpAddress,PublicDnsName,State.Name]",
                             "--output", "json"], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("Cannot read the current node addresses from EC2; check the AWS profile and session")
    current = {row[0]: row[1:] for row in json.loads(result.stdout)}
    for name, node in inventory.items():
        ip, dns, status = current.get(node["id"], (None, None, "missing"))
        node["state"] = status
        node["public_ip"], node["public_dns"] = (ip, dns) if status == "running" else (None, None)
        if status != "running" and not allow_down:
            raise RuntimeError(f"Node {name} is {status}; start it first")
    return topology, inventory, placement


def validate_topology(topology):
    placement = {}
    for node, spec in topology["nodes"].items():
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", node):
            raise ValueError(f"Invalid node name: {node}")
        for service in spec["services"]:
            if service in placement:
                raise ValueError(f"Duplicate service: {service}")
            placement[service] = node
    for pair in (("waf", "waf-relay"), ("media-server", "media-recorder")):
        if placement.get(pair[0]) != placement.get(pair[1]):
            raise ValueError(f"Shared local volume requires co-location: {pair}")
    for service in ("media-origin-1", "media-ingress", "media-router"):
        if service in placement and placement[service] != placement.get("media-server"):
            raise ValueError("Media pool requires co-location for recording volume and router namespace")
    for name in (topology["manager"], topology.get("builder", topology["manager"])):
        if name not in topology["nodes"]:
            raise ValueError(f"Unknown management node: {name}")
    return placement


class Nodes:
    def __init__(self, key: str, known_hosts: str, allow_down=False):
        self.topology, self.inventory, self.placement = load(allow_down)
        self.manager = self.topology["manager"]
        self.control = os.path.expanduser("~/.ssh/vault-tv-p4")
        self.aliases = {node: 'vault-'+value['id'] for node,value in self.inventory.items()}
        # Bind trust to EC2 identity, so a legitimate stop/start address change
        # cannot collide with another node's previous public-IP host entry.
        if Path(known_hosts).exists():
            for node,value in self.inventory.items():
                alias=self.aliases[node]
                found=subprocess.run(['ssh-keygen','-F',alias,'-f',known_hosts],capture_output=True)
                if found.returncode==0 or not value.get('public_ip'):continue
                prior=subprocess.run(['ssh-keygen','-F',value['public_ip'],'-f',known_hosts],capture_output=True,text=True)
                for line in prior.stdout.splitlines():
                    parts=line.split()
                    if len(parts)>=3 and parts[1] in ('ssh-ed25519','ssh-rsa','ecdsa-sha2-nistp256'):
                        with Path(known_hosts).open('a') as output:output.write(alias+' '+parts[1]+' '+parts[2]+'\n')
        self.base = ["ssh", "-i", key, "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={known_hosts}",
                     "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=30", "-o", "LogLevel=ERROR",
                     "-o", "ControlMaster=auto", "-o", "ControlPersist=120"]
        self._labels = None

    def ssh(self, node: str, command: str, *, label="remote command", check=True, timeout=1800, stdin=None, _retry=True) -> str:
        if not self.inventory[node].get("public_ip"):
            raise NodeUnavailable(f"[{node}] is {self.inventory[node].get('state', 'unavailable')}")
        target = "ubuntu@" + self.inventory[node]["public_ip"]
        identity=self.inventory[node].get('id',node+'-'+self.inventory[node]['public_ip'])
        options=['-o','HostKeyAlias='+self.aliases.get(node,'vault-'+identity),
                 # %C already hashes host, port and user; adding the ID overflows macOS's 104-byte socket path.
                 '-o',f'ControlPath={self.control}-%C']
        try:
            result = subprocess.run([*self.base, *options, target, command], input=stdin, capture_output=True,
                                    timeout=timeout, text=stdin is None or isinstance(stdin, str))
        except subprocess.TimeoutExpired:
            # The exception would carry the command (and any token in it); keep only the operation.
            raise NodeUnavailable(f"[{node}] {label} timed out after {timeout} s") from None
        out = result.stdout if isinstance(result.stdout, str) else result.stdout.decode(errors="replace")
        err = result.stderr if isinstance(result.stderr, str) else result.stderr.decode(errors="replace")
        if result.returncode == 255 and not out:
            if _retry:
                # Operator networks can change mid-campaign. Only retry a connection
                # which produced no remote output; measurement starts also use flock.
                global ACCESS_REFRESHED_AT
                with ACCESS_LOCK:
                    if time.monotonic() - ACCESS_REFRESHED_AT > 30:
                        from power import refresh_operator_access
                        refresh_operator_access()
                        ACCESS_REFRESHED_AT = time.monotonic()
                return self.ssh(node, command, label=label, check=check, timeout=timeout, stdin=stdin, _retry=False)
            raise NodeUnavailable(f"[{node}] {label}: SSH connection failed")
        if check and result.returncode:
            # The command may carry tokens; report only the node, the operation and the remote output.
            raise RuntimeError(f"[{node}] {label} failed (exit {result.returncode})\n{(out + err)[-3000:]}")
        return out

    def each(self, function, nodes=None):
        nodes = list(nodes or self.inventory)
        with ThreadPoolExecutor(len(nodes)) as pool:
            return dict(zip(nodes, pool.map(function, nodes)))

    def labels(self) -> str:
        """Hashes that make Compose recreate the edge after a certificate or config change, taken from the
        manager so every node computes the same service configuration."""
        if self._labels is None:
            names = " ".join(f"{STATE}/{f}" for f in LABEL_FILES.values())
            sums = n_split(self.ssh(self.manager, f"sha256sum {names} 2>/dev/null", label="label hashes", check=False))
            self._labels = " ".join(f"{key}={sums[f'{STATE}/{f}']}" for key, f in LABEL_FILES.items()
                                    if f"{STATE}/{f}" in sums)
        return self._labels

    def compose(self, node: str, args: str, *, timeout=1800, check=True, label="docker compose") -> str:
        files = " ".join(f"-f {f}" for f in FILES)
        cmd = (f"cd {REMOTE} && {self.labels()} "
               f"docker compose --env-file {STATE}/environment.env -p {PROJECT} {files} {args}")
        return self.ssh(node, cmd, timeout=timeout, check=check, label=label)

    def model(self):
        return json.loads(self.compose(self.manager, "--profile cold-spare config --format json", label="compose config"))


def n_split(output: str) -> dict:
    return {path: digest for digest, path in (line.split(None, 1) for line in output.splitlines() if line)}


def log(message: str):
    print(time.strftime("%H:%M:%S"), message, flush=True)


def public_context() -> ssl.SSLContext:
    """TLS context with public roots. python.org Python on macOS ships without system roots, so add
    certifi's bundle when installed, otherwise the macOS system root keychain."""
    context = ssl.create_default_context()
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
    return context


def public_ip() -> str:
    """Operator's public IPv4 as a /32."""
    with urllib.request.urlopen("https://checkip.amazonaws.com", timeout=10, context=public_context()) as response:
        return str(ipaddress.IPv4Address(response.read().decode().strip())) + "/32"


def code_archive():
    return subprocess.run(["tar", "-C", str(HERE), "--exclude", "terraform", "--exclude", ".state",
                           "--exclude", "__pycache__", "-czf", "-", "."],
                          capture_output=True, check=True).stdout


def stage_sync(n: Nodes, ref: str):
    archive = code_archive()

    def sync(node):
        deadline = time.monotonic() + 900
        while True:  # user data installs Docker and clones the repository after the instance boots
            try:
                if n.ssh(node, "test -f /var/lib/vault-node-ready && docker info >/dev/null && echo ready",
                         label="bootstrap check", timeout=30).strip() == "ready":
                    break
            except RuntimeError:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError(f"[{node}] bootstrap did not finish in 15 min")
            time.sleep(10)
        n.ssh(node, f"cd {REMOTE} && git fetch -q origin {shlex.quote(ref)} && git checkout -q --detach FETCH_HEAD "
                    f"&& mkdir -p infra/cloud && tar -C infra/cloud -xzf -", stdin=archive, label="checkout")
        return n.ssh(node, f"git -C {REMOTE} rev-parse --short HEAD").strip()
    shas = n.each(sync)
    if len(set(shas.values())) != 1:
        raise RuntimeError(f"Nodes differ: {shas}")
    log(f"sync: every node at {next(iter(shas.values()))} ({ref})")


def stage_swarm(n: Nodes):
    manager_ip = n.inventory[n.manager]["private_ip"]
    state = n.ssh(n.manager, "docker info --format '{{.Swarm.LocalNodeState}}'").strip()
    if state != "active":
        n.ssh(n.manager, f"docker swarm init --advertise-addr {manager_ip}", label="swarm init")
    token = n.ssh(n.manager, "docker swarm join-token -q worker", label="swarm token").strip()

    def join(node):
        if node == n.manager:
            return "manager"
        if n.ssh(node, "docker info --format '{{.Swarm.LocalNodeState}}'").strip() != "active":
            n.ssh(node, f"docker swarm join --token {token} --advertise-addr {n.inventory[node]['private_ip']} {manager_ip}:2377",
                  label="swarm join")
        return "worker"
    n.each(join)
    nodes = n.ssh(n.manager, "docker node ls --format '{{.Hostname}} {{.Status}}'").split("\n")
    log(f"swarm: {len([x for x in nodes if 'Ready' in x])} nodes ready")


def stage_init(n: Nodes, public_dir: Path):
    edge = n.inventory[next(k for k, v in n.topology["nodes"].items() if 3445 in v["public_ports"])]
    media = n.inventory[next(k for k, v in n.topology["nodes"].items() if 11938 in v["public_ports"])]
    n.ssh(n.manager, f"cd {REMOTE} && (test -f {STATE}/environment.env || python3 infra/local/dev.py init)",
          timeout=900, label="dev.py init")
    out = n.ssh(n.manager, f"cd {REMOTE} && python3 infra/cloud/state.py prepare --edge-host {edge['public_host']} "
                           f"--edge-ip {edge['public_ip']} --media-host {media['public_host']} --media-ip {media['public_ip']}",
                label="state.py prepare")
    # Certificates are generated by the private manager and distributed by stage_state.
    chain, key = public_dir / "fullchain.pem", public_dir / "privkey.pem"
    if not (chain.is_file() and key.is_file()):
        from public_tls import ensure_certificates
        ensure_certificates(n)
    if chain.is_file() and key.is_file() and f"CN={edge['public_host']}" in subprocess.run(
            ["openssl", "x509", "-in", str(chain), "-noout", "-subject"], capture_output=True, text=True).stdout.replace(" ", ""):
        n.ssh(n.manager, f"umask 022 && cat > {STATE}/public.crt", stdin=chain.read_text(), label="public certificate")
        n.ssh(n.manager, f"umask 022 && cat > {STATE}/public.key", stdin=key.read_text(), label="public key")
        source = "trusted certificate"
    elif n.ssh(n.manager, f"test -f {STATE}/public.json && openssl x509 -in {STATE}/public.crt "
                             f"-noout -checkip {edge['public_ip']} -checkend 43200 >/dev/null 2>&1 && echo valid",
               check=False, label="existing public certificate").strip() == "valid":
        source = "existing trusted IP certificate"
    else:
        n.ssh(n.manager, f"cp {STATE}/web.crt {STATE}/public.crt && cp {STATE}/web.key {STATE}/public.key",
              label="public certificate")
        source = "project CA (install ca.crt in clients)"
    n._labels = None
    log("init: " + out.strip() + f" · public certificate: {source}")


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
            elif name == "edge":
                # Swarm reserves a load-balancer endpoint on every overlay. Keep it away
                # from the fixed .2/.3/.4 WAF/Caddy addresses, just as on the API networks.
                options.append(f"--ip-range {edge_dynamic_range(env[subnet])}")
        n.ssh(n.manager, f"docker network create {' '.join(options)} {full}", label=f"network {full}")
    log(f"networks: {len(INTERNAL | PUBLIC)} overlay networks present")


def edge_dynamic_range(subnet):
    return str(list(ipaddress.ip_network(subnet).subnets(prefixlen_diff=1))[-1])


def worker_state(source: tarfile.TarFile, model: dict, services: list[str]) -> tuple[bytes, int]:
    """Archive with the files the node's services mount, the public CA and an environment in which every
    secret those services do not use is replaced. Compose still needs every variable to parse the
    project, but a worker never receives the CA key or another service's credentials."""
    defs = [model["services"][s] for s in services if s in model["services"]]
    used = json.dumps(defs)
    wanted = {"ca.crt"}
    for spec in defs:
        for volume in spec.get("volumes", []):
            path = volume.get("source", "")
            if volume.get("type") == "bind" and path.startswith(STATE + "/"):
                wanted.add(path[len(STATE) + 1:])
    out = io.BytesIO()
    kept = 0
    with tarfile.open(fileobj=out, mode="w:gz") as target:
        for member in source.getmembers():
            name = member.name.split("/", 1)[1] if "/" in member.name else ""
            if member.name == ".state-local":
                target.addfile(member)
            elif name == "environment.env":
                lines = []
                for line in source.extractfile(member).read().decode().splitlines():
                    key, _, value = line.partition("=")
                    credential = key != "STREAMING_MEDIA_ORIGINS" and (bool(SECRET_NAME.search(key)) or len(value) >= 20)
                    lines.append(f"{key}={UNUSED}" if credential and value and value not in used else f"{key}={value}")
                data = ("\n".join(lines) + "\n").encode()
                info = copy.copy(member)  # the source members are shared by every node's archive
                info.size = len(data)
                target.addfile(info, io.BytesIO(data))
            elif name != "ca.key" and any(name == w or name.startswith(w + "/") for w in wanted):
                target.addfile(member, source.extractfile(member) if member.isfile() else None)
                kept += member.isfile()
    return out.getvalue(), kept


def stage_state(n: Nodes):
    import base64
    blob = base64.b64decode(n.ssh(n.manager, f"sudo tar -C {STATE_PARENT} -czf - .state-local | base64 -w0",
                                  label="read state"))
    source = tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz")
    model = n.model()

    # tarfile is not thread-safe: build every archive first, then send them in parallel.
    archives = {node: worker_state(source, model, spec["services"])
                for node, spec in n.topology["nodes"].items() if node != n.manager}

    def copy(node):
        if node == n.manager:
            return "full state (signs certificates)"
        archive, kept = archives[node]
        # Update in place: the Gateways bind-mount ssr-failover and other services single files, so the
        # directory and inodes must survive, and the current SSR selection must not be reset.
        n.ssh(node, f"sudo rm -rf {STATE}.new && sudo mkdir -p {STATE}.new {STATE} "
                    f"&& sudo tar -C {STATE}.new --strip-components=1 -xzpf - "
                    f"&& sudo chown ubuntu:ubuntu {STATE} && sudo chmod 700 {STATE} "
                    f"&& sudo rsync -a --inplace --delete --exclude ssr-failover/active --exclude 'ssr-failover/.active-*' "
                    f"{STATE}.new/ {STATE}/ "
                    f"&& if [ -d {STATE}.new/ssr-failover ]; then sudo rsync -a --ignore-existing "
                    f"{STATE}.new/ssr-failover/ {STATE}/ssr-failover/; fi "
                    f"&& sudo rm -rf {STATE}.new && test ! -e {STATE}/ca.key",
              stdin=archive, label="write state")
        return f"{kept} files"
    for node, result in n.each(copy).items():
        log(f"state {node}: {result}")


def images_needed(n: Nodes):
    """Map each node to the services it must build (owners of the images its services run)."""
    services = n.model()["services"]
    builder = {spec["image"]: name for name, spec in services.items() if "build" in spec and "image" in spec}
    return {node: sorted({builder[services[s]["image"]] for s in spec["services"]
                          if services.get(s, {}).get("image") in builder})
            for node, spec in n.topology["nodes"].items()}


def stage_build(n: Nodes):
    if n.topology.get("builder"):
        from registry import build_publish
        build_publish(n, terraform_output("image_repositories"), terraform_output("aws"))
        return
    plan = images_needed(n)

    def build(node):
        if not plan[node]:
            return "nothing to build"
        start = time.monotonic()
        n.compose(node, "--profile cold-spare build " + " ".join(plan[node]), timeout=5400, label="build")
        return f"{' '.join(plan[node])} in {int(time.monotonic() - start)} s"
    for node, result in n.each(build).items():
        log(f"build {node}: {result}")


def anchor_networks(n: Nodes, model: dict):
    """A Swarm worker only resolves an attachable overlay once it has a local endpoint on it, so a
    container that joins several networks fails on the second one. Keep one idle anchor per network
    and node; each anchor joins a single network, so no extra container bridges two segments."""
    def anchor(node):
        if node == n.manager:
            return 0  # the manager resolves every network; an anchor there could take a fixed edge address
        wanted = set()
        for svc in n.topology["nodes"][node]["services"]:
            wanted |= set((model["services"].get(svc, {}).get("networks") or {}).keys())
        names = {model["networks"][key]["name"] for key in wanted}
        present = set(n.ssh(node, "docker ps -a --filter label=vault.anchor --format '{{.Names}}'").split())
        running = set(n.ssh(node, "docker ps --filter label=vault.anchor --format '{{.Names}}'").split())
        for name in sorted(names):
            if f"anchor-{name}" in present and f"anchor-{name}" not in running:
                # After an EC2 stop/start the anchor's restart policy fires before the node rejoins the
                # overlay, so it stays exited and the network is missing for the services on this node.
                n.ssh(node, f"docker start anchor-{name} >/dev/null 2>&1 || docker rm -f anchor-{name}",
                      timeout=120, label=f"restart anchor {name}")
                if f"anchor-{name}" in set(n.ssh(node, "docker ps --filter label=vault.anchor --format '{{.Names}}'").split()):
                    continue
                present.discard(f"anchor-{name}")
            if f"anchor-{name}" not in present:
                n.ssh(node, f"docker run -d --name anchor-{name} --label vault.anchor=1 --restart unless-stopped "
                            f"--network {name} --network-alias anchor-{node}-{name} busybox:1.37 sleep infinity",
                      timeout=300, label=f"anchor {name}")
        return len(names)
    for node, count in n.each(anchor).items():
        log(f"up: {node} anchored on {count} networks")


def stage_up(n: Nodes):
    if n.topology.get("builder"):
        from registry import pull_images
        pull_images(n, terraform_output("aws"))
    model = n.model()
    anchor_networks(n, model)
    for number, wave in enumerate(WAVES, 1):
        groups: dict[str, list[str]] = {}
        for item in wave:
            if item == "@broker-reconcile":
                out = n.ssh(n.placement["broker-1"], f"cd {REMOTE} && python3 infra/cloud/state.py broker-reconcile",
                            timeout=600, label="broker reconcile")
                log("up: " + out.strip())
            elif item != "@audit-upgrade" and item in model["services"]:  # older commits lack some services
                groups.setdefault(n.placement[item], []).append(item)

        def start(node):
            services = groups[node]
            regular = [s for s in services if s not in ONE_SHOT | OPTIONAL]
            if regular:
                up = "up -d --no-deps --no-build --wait --wait-timeout 300 " + " ".join(regular)
                try:
                    n.compose(node, up, timeout=900, label="up " + " ".join(regular))
                except RuntimeError:
                    # Recreating the last local endpoint of an overlay on the manager can leave the new
                    # container created but unattached ("network not found"); a fresh create succeeds.
                    stuck = n.compose(node, "ps -a -q --status created " + " ".join(regular)).split()
                    if not stuck:
                        raise
                    n.ssh(node, "docker rm -f " + " ".join(stuck), label="remove half-created containers")
                    n.compose(node, up, timeout=900, label="up " + " ".join(regular))
            for svc in services:
                if svc in ONE_SHOT:
                    n.compose(node, f"up -d --no-deps --no-build {svc}", timeout=600, label=f"up {svc}")
                    cid = n.compose(node, f"ps -a -q {svc}").strip()
                    code = n.ssh(node, f"docker wait {cid}", timeout=600).strip()
                    if code != "0":
                        raise RuntimeError(f"{svc} exited {code}: " + n.ssh(node, f"docker logs --tail 40 {cid} 2>&1"))
                elif svc in OPTIONAL:
                    n.compose(node, f"--profile cold-spare up --no-deps --no-build --no-start {svc}",
                              timeout=600, label=f"create {svc}")
            return ", ".join(services)
        if groups:
            for node, result in n.each(start, groups).items():
                log(f"up wave {number} {node}: {result}")
        if "@audit-upgrade" in wave:
            out = n.ssh(n.placement["audit-db"], f"cd {REMOTE} && python3 infra/cloud/state.py audit-upgrade",
                        label="audit upgrade")
            log("up: " + out.strip())


def stage_check(n: Nodes, ca_out: Path):
    ca = n.ssh(n.manager, f"cat {STATE}/ca.crt")
    ca_out.parent.mkdir(parents=True, exist_ok=True)
    ca_out.write_text(ca)
    origin = dict(line.split("=", 1) for line in n.ssh(n.manager, f"cat {STATE}/environment.env").splitlines()
                  if line.startswith(("WEB_ORIGIN=", "MOBILE_ORIGIN=", "CLOUD_MEDIA_HOST=", "P1_RTMPS_PORT=")))
    context = public_context()
    context.load_verify_locations(cafile=str(ca_out))  # public CAs, plus the project CA when it serves the entry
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
            if "MOBILE_ORIGIN" in origin:  # mobile entry (ADR-040): API only, no Web SSR
                with opener.open(origin["MOBILE_ORIGIN"] + "/api/taxonomy", timeout=10) as response:
                    assert "categories" in json.load(response)
            break
        except Exception as exc:  # noqa: BLE001 - report the last failure after the deadline
            if time.monotonic() > deadline:
                raise RuntimeError(f"HTTPS check failed: {exc}") from exc
            time.sleep(5)
    sha = n.ssh(n.manager, f"git -C {REMOTE} rev-parse HEAD").strip()
    log(f"check: ready {origin['WEB_ORIGIN']} (CA: {ca_out}) · SSR {selected(n)}")
    if "MOBILE_ORIGIN" in origin:
        log(f"check: mobile entry {origin['MOBILE_ORIGIN']}")
    log(f"check: RTMPS rtmps://{origin['CLOUD_MEDIA_HOST']}:{origin['P1_RTMPS_PORT']}/live · commit {sha}")


# --- B3: SSR reserve shared by both Gateways (ADR-035) on two different nodes -----------------------------

def gateway_nodes(n: Nodes):
    return sorted({n.placement["gateway"], n.placement["gateway-2"]})


def selected(n: Nodes) -> str:
    """Selection seen by the Gateway nodes that answer; a node that is down has no Gateway to steer."""
    values = {}
    for node in gateway_nodes(n):
        try:
            values[node] = n.ssh(node, f"cat {STATE}/ssr-failover/active 2>/dev/null || echo unavailable",
                                 label="read selector", timeout=10).strip()
        except NodeUnavailable:
            continue
    if not values:
        return "unavailable"
    return next(iter(values.values())) if len(set(values.values())) == 1 else f"inconsistent {values}"


def select(n: Nodes, role: str):
    """Atomic replacement of the selector on every Gateway node that answers (the Gateways mount the directory)."""
    def write(node):
        try:
            n.ssh(node, f"cd {STATE}/ssr-failover && printf '{role}\\n' > .active-next && "
                        f"chmod 644 .active-next && mv -f .active-next active", label="select SSR", timeout=15)
            return True
        except NodeUnavailable:
            return False
    written = n.each(write, gateway_nodes(n))
    if not any(written.values()):
        raise RuntimeError("No Gateway node answered; selector unchanged")
    for node, ok in written.items():
        if not ok:
            log(f"ssr: {node} is down; run `ssr --to {role}` again when it returns")


def public_page(n: Nodes, deadline: float) -> float | None:
    """Seconds until the public entry renders the page again, or None after the deadline."""
    origin = next(line.split("=", 1)[1] for line in n.ssh(n.manager, f"cat {STATE}/environment.env").splitlines()
                  if line.startswith("WEB_ORIGIN="))
    context = public_context()
    ca = Path(os.path.expanduser("~/vault-tv-p4/ca.crt"))
    if ca.is_file():
        context.load_verify_locations(cafile=str(ca))
        context.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context))
    start = time.monotonic()
    while time.monotonic() < deadline:
        try:
            request = urllib.request.Request(origin + "/", headers={"Accept": "text/html"})
            with opener.open(request, timeout=5) as response:
                if response.status == 200 and '<div id="root">' in response.read().decode():
                    return time.monotonic() - start
        except Exception:  # noqa: BLE001 - keep polling until the deadline
            pass
        time.sleep(1)
    return None


def probe(n: Nodes, service: str, path: str = "/readyz") -> int:
    """Ask the SSR process itself, on its node, with the project CA. A stopped container, a hung process
    or an unreachable node all count as a failure (0)."""
    script = ("require('https').get({host:'localhost',port:3443,path:'%s',ca:require('fs').readFileSync("
              "'/run/secrets/ca.crt'),timeout:2000},r=>{console.log(r.statusCode);process.exit(0)})"
              ".on('error',()=>{console.log(0);process.exit(0)})" % path)
    cmd = f"timeout 4 docker exec {PROJECT}-{service}-1 node -e {shlex.quote(script)} 2>/dev/null || echo 0"
    try:
        out = n.ssh(n.placement[service], cmd, check=False, timeout=10, label=f"probe {service}").split()
    except NodeUnavailable:
        return 0
    return int(out[0]) if out and out[0].isdigit() else 0


def activate_spare(n: Nodes, t0: float):
    node = n.placement["web-spare"]
    n.compose(node, "--profile cold-spare up -d --no-deps --no-build web-spare", timeout=120, label="start web-spare")
    log(f"ssr: web-spare starting on {node} (+{time.monotonic() - t0:.1f} s)")
    deadline = time.monotonic() + 45
    while probe(n, "web-spare") != 204:
        if time.monotonic() > deadline:
            raise RuntimeError("web-spare was not ready within 45 s; selector unchanged")
        time.sleep(1)
    select(n, "spare")
    log(f"ssr: the Gateways now use web-spare (+{time.monotonic() - t0:.1f} s)")
    if public_page(n, time.monotonic() + 30) is None:
        raise RuntimeError("The public entry did not render the page from the reserve within 30 s")
    log(f"ssr: the public entry renders the page again (+{time.monotonic() - t0:.1f} s after the first failure)")


def stage_ssr(n: Nodes, to: str | None, watch: bool):
    if to == "spare":
        activate_spare(n, time.monotonic())
    elif to == "primary":
        if probe(n, "web") != 204:
            raise RuntimeError("The primary SSR is not ready; selector unchanged")
        select(n, "primary")
        n.compose(n.placement["web-spare"], "--profile cold-spare stop web-spare", timeout=120, label="stop web-spare")
        log("ssr: both Gateways use web again; web-spare stopped")
    if watch:
        log("ssr: watching web (two consecutive failures activate the reserve); Ctrl-C to stop")
        failures = 0
        first_failure = None
        while True:
            if probe(n, "web") == 204:
                failures, first_failure = 0, None
            else:
                failures += 1
                first_failure = first_failure or time.monotonic()
                log(f"ssr: web probe failed ({failures})")
                if failures >= 2 and selected(n) == "primary":
                    activate_spare(n, first_failure)
                    log(f"ssr: recovered {time.monotonic() - first_failure:.1f} s after the first failure")
                    return
            time.sleep(1)
    log(f"ssr: selector = {selected(n)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("stage", choices=("sync", "swarm", "init", "networks", "state", "build", "up", "check", "all", "ssr"))
    parser.add_argument("--ref", default="develop", help="branch, tag or commit to deploy (default: develop)")
    parser.add_argument("--to", choices=("primary", "spare"), help="ssr: switch both Gateways to this SSR")
    parser.add_argument("--watch", action="store_true", help="ssr: activate the reserve after two failed probes")
    parser.add_argument("--key", default=os.path.expanduser("~/.ssh/vault-tv-p4"))
    parser.add_argument("--known-hosts", default=os.path.expanduser("~/.ssh/vault-tv-p4.known_hosts"))
    parser.add_argument("--ca-out", default=os.path.expanduser("~/vault-tv-p4/ca.crt"))
    parser.add_argument("--public-cert-dir", default=os.path.expanduser("~/vault-tv-p4/public"),
                        help="fullchain.pem and privkey.pem for the public name of the edge (never versioned)")
    args = parser.parse_args()
    n = Nodes(args.key, args.known_hosts, allow_down=args.stage == "ssr")
    stages = ["sync", "swarm", "init", "networks", "state", "build", "up", "check"] if args.stage == "all" else [args.stage]
    for stage in stages:
        if stage == "sync":
            stage_sync(n, args.ref)
        elif stage == "check":
            stage_check(n, Path(args.ca_out))
        elif stage == "ssr":
            stage_ssr(n, args.to, args.watch)
        elif stage == "init":
            stage_init(n, Path(args.public_cert_dir))
        else:
            globals()[f"stage_{stage}"](n)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:  # NodeUnavailable included; messages never carry the remote command
        sys.exit(str(error))
    except KeyboardInterrupt:
        sys.exit(130)
