#!/usr/bin/env python3
"""Cloud additions to the local installation state (infra/p1/.state-local), run on the nodes.

prepare          After `dev.py init` on the manager: Consul credentials, B3 reserve certificate and selector,
                 public certificates and origin.
broker-reconcile On the broker-1 node: form the three-node RabbitMQ cluster and import the topology.
audit-upgrade    On the audit-db node: widen the audit producer check (same as `dev.py up`).

Secrets stay in the state directory; nothing is printed.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
import runpy
import secrets
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
os.environ["P1_PROFILE"] = "local"
MANAGE = runpy.run_path(str(ROOT / "infra/p1/manage.py"), run_name="vault_cloud")
STATE: Path = MANAGE["STATE"]
RUN = MANAGE["run"]
COMPOSE_FILES = ["compose.yaml", "infra/broker/compose.yaml", "infra/audit/compose.yaml",
                 "infra/local/compose.service-discovery.yaml", "infra/local/compose.ssr-cold-spare.yaml",
                 "infra/cloud/compose.cloud.yaml", "infra/cloud/compose.media-pool.yaml"]


def read_env() -> dict[str, str]:
    return dict(line.split("=", 1) for line in (STATE / "environment.env").read_text().splitlines() if line)


def write_env(values: dict[str, str]) -> None:
    path = STATE / "environment.env"
    temporary = path.with_suffix(".cloud.tmp")
    temporary.write_text("".join(f"{key}={value}\n" for key, value in sorted(values.items())))
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)


def compose(*args: str, timeout: int = 180) -> str:
    env = {**os.environ, **read_env()}
    cmd = ["docker", "compose", "--env-file", str(STATE / "environment.env"), "-p", MANAGE["PROJECT"]]
    for name in COMPOSE_FILES:
        cmd += ["-f", str(ROOT / name)]
    return RUN([*cmd, *args], cwd=ROOT, env=env, timeout=timeout)


def reissue(name: str, names: list[str]) -> None:
    """Reissue one leaf certificate with the local CA, keeping its key and internal names."""
    with tempfile.TemporaryDirectory(prefix=".cloud-", dir=STATE) as temporary:
        temporary = Path(temporary)
        (temporary / "leaf.ext").write_text(
            "basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\n"
            "extendedKeyUsage=serverAuth\nsubjectAltName=" + ",".join(dict.fromkeys(names)) + "\n")
        RUN(["openssl", "req", "-new", "-key", str(STATE / f"{name}.key"), "-out", str(temporary / "leaf.csr"),
             "-subj", f"/CN={name}"])
        RUN(["openssl", "x509", "-req", "-in", str(temporary / "leaf.csr"), "-CA", str(STATE / "ca.crt"),
             "-CAkey", str(STATE / "ca.key"), "-set_serial", "0x" + os.urandom(16).hex(),
             "-out", str(temporary / "leaf.crt"), "-days", "90", "-sha256", "-extfile", str(temporary / "leaf.ext")])
        os.chmod(temporary / "leaf.crt", 0o644)
        os.replace(temporary / "leaf.crt", STATE / f"{name}.crt")


def prepare(edge_host: str, edge_ip: str, media_host: str, media_ip: str) -> None:
    # Read the state directly: once the public origin is set, the LAN validation of manage.py no longer applies.
    env = {**os.environ, **read_env()}
    if not (STATE / "consul.json").is_file():
        runpy.run_path(str(ROOT / "infra/local/discovery_config.py"))["initialize"](env, STATE, RUN)
    # B3 (ADR-035): certificate of the cold reserve and the selector both Gateways mount.
    runpy.run_path(str(ROOT / "infra/local/notifications_config.py"))["certificate"](STATE, RUN, "web-spare", ())
    selection = STATE / "ssr-failover"
    if not (selection / "active").is_file():
        selection.mkdir(mode=0o755, exist_ok=True)
        (selection / "active").write_text("primary\n", encoding="ascii")
        (selection / "active").chmod(0o644)
    https_port = env["P1_HTTPS_PORT"]
    reissue("web", ["DNS:web", "DNS:proxy", "DNS:localhost", "IP:127.0.0.1", "DNS:" + edge_host, "IP:" + edge_ip])
    reissue("mediamtx", ["DNS:mediamtx", "DNS:media-server", "DNS:localhost", "IP:127.0.0.1",
                         "DNS:" + media_host, "IP:" + media_ip])
    runpy.run_path(str(ROOT / "infra/local/notifications_config.py"))["certificate"](STATE, RUN, "media-origin-1", ())
    reissue("media-origin-1", ["DNS:media-origin-1", "DNS:" + media_host, "IP:" + media_ip])
    if not (STATE / "media-public.crt").exists():
        for source, target in (("mediamtx.crt", "media-public.crt"), ("mediamtx.key", "media-public.key")):
            (STATE / target).write_bytes((STATE / source).read_bytes())
            (STATE / target).chmod(0o644)
    RUN(["openssl", "x509", "-in", str(STATE / "ca.crt"), "-outform", "DER", "-out", str(STATE / "ca.cer")])
    values = read_env()
    values.update(LOCAL_PUBLIC_HOST=edge_host, LOCAL_LAN_IP=edge_ip, LOCAL_HTTPS_BIND="0.0.0.0",
                  WEB_ORIGIN=f"https://{edge_host}:{https_port}", CLOUD_MEDIA_HOST=media_host)
    values["STREAMING_MEDIA_ORIGINS"] = json.dumps([
        {"id": "media-origin-0", "controlUrl": "https://media-server:9997", "hlsUrl": "https://media-server:8888", "capacity": 5},
        {"id": "media-origin-1", "controlUrl": "https://media-origin-1:9997", "hlsUrl": "https://media-origin-1:8888", "capacity": 5},
    ], separators=(",", ":"))
    values.setdefault("STREAMING_MEDIA_ORIGIN_OPERATOR_TOKEN", secrets.token_urlsafe(48))
    for index in range(2):
        node = f"media-origin-{index}"
        token = hmac.new(values["MEDIA_AUTH_TOKEN"].encode(), f"vault-tv/media-origin/v1:{node}".encode(), hashlib.sha256).hexdigest()
        values[f"MEDIA_ORIGIN_{index}_AUTH_URL"] = f"https://mediamtx:{token}@live:8090/internal/media/auth/{node}"
    if "P1_MOBILE_HTTPS_PORT" in values:  # mobile entry of the WAF (ADR-040), same public name
        values["MOBILE_ORIGIN"] = f"https://{edge_host}:{values['P1_MOBILE_HTTPS_PORT']}"
    write_env(values)
    (STATE / "Caddyfile").write_text(MANAGE["render_proxy"](2))
    if "render_mobile_proxy" in MANAGE:
        (STATE / "Caddyfile.mobile").write_text(MANAGE["render_mobile_proxy"](2))
        os.chmod(STATE / "Caddyfile.mobile", 0o600)
    mobile = f"; mobile {values['MOBILE_ORIGIN']}" if "MOBILE_ORIGIN" in values else ""
    print(f"Cloud origin {values['WEB_ORIGIN']}{mobile}; RTMPS rtmps://{media_host}:{env['P1_RTMPS_PORT']}/live")


def broker_reconcile() -> None:
    MANAGE["reconcile_broker_cluster"](read_env(), timeout=300,
                                       runner=lambda *args, timeout=120: compose(*args, timeout=timeout))
    print("RabbitMQ: three members and quorum queues verified")


def audit_upgrade() -> None:
    compose("exec", "-T", "audit-db", "psql", "-v", "ON_ERROR_STOP=1", "-q", "-U", "audit_owner", "-d", "audit",
            "-c", MANAGE["AUDIT_UPGRADE"])
    print("Audit store accepts WAF evidence")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("prepare", "broker-reconcile", "audit-upgrade"))
    parser.add_argument("--edge-host")
    parser.add_argument("--edge-ip")
    parser.add_argument("--media-host")
    parser.add_argument("--media-ip")
    args = parser.parse_args()
    if args.action == "prepare":
        if not all((args.edge_host, args.edge_ip, args.media_host, args.media_ip)):
            parser.error("prepare requires --edge-host, --edge-ip, --media-host and --media-ip")
        prepare(args.edge_host, args.edge_ip, args.media_host, args.media_ip)
    elif args.action == "broker-reconcile":
        broker_reconcile()
    else:
        audit_upgrade()


if __name__ == "__main__":
    main()
