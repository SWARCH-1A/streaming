"""Provision the optional B4 Consul registry without rotating installation credentials (ADR-036).

Every secret is generated once into a private seed (``consul-secrets.json``, never mounted). Each
runtime receives only the derived file it needs: Consul its configuration, the provisioning job the
management credential and the token IDs, the registrar its write token and Web SSR its read token.
"""
import base64
import json
from pathlib import Path
import re
import runpy
import secrets
import uuid

certificate = runpy.run_path(str(Path(__file__).with_name("notifications_config.py")))["certificate"]
SERVICE = "gateway-api"
ELIGIBLE = ("gateway", "gateway-2")
ROLES = ("agent", "registrar", "ssr")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


def _token():
    return {"accessor": str(uuid.uuid4()), "secret": str(uuid.uuid4())}


def _seed(path):
    if path.is_file():
        seed = json.loads(path.read_text())
    else:
        seed = {"management": str(uuid.uuid4()), "gossip": base64.b64encode(secrets.token_bytes(32)).decode(),
                **{role: _token() for role in ROLES}}
        path.touch(mode=0o600)
        path.write_text(json.dumps(seed, indent=2) + "\n")
    path.chmod(0o600)
    values = [seed["management"], *(seed[role][key] for role in ROLES for key in ("accessor", "secret"))]
    if not all(UUID.fullmatch(value) for value in values) or len(base64.b64decode(seed["gossip"])) != 32:
        raise RuntimeError("consul-secrets.json is invalid; restore it or remove the B4 state")
    return seed


def _write(path, content):
    # Preserve the inode used by existing read-only bind mounts. Runtimes use other UIDs;
    # the host parent of the state stays 0700 like the other mounted secrets.
    if not path.is_file() or path.read_text() != content:
        path.write_text(content)
    path.chmod(0o644)


def server_configuration(seed):
    return {
        "node_name": "consul",
        "datacenter": "vaulttv",
        "server": True,
        "bootstrap_expect": 1,
        "client_addr": "0.0.0.0",
        # HTTPS API only: no plaintext HTTP, DNS or gRPC listener.
        "ports": {"http": -1, "https": 8501, "dns": -1, "grpc": -1, "grpc_tls": -1},
        "ui_config": {"enabled": False},
        "disable_update_check": True,
        "encrypt": seed["gossip"],
        # HTTP checks verify the Gateway certificate with the project CA and the instance name.
        "enable_agent_tls_for_checks": True,
        "tls": {"defaults": {"ca_file": "/run/secrets/ca.crt", "cert_file": "/run/secrets/consul.crt",
                             "key_file": "/run/secrets/consul.key", "verify_incoming": False}},
        "acl": {"enabled": True, "default_policy": "deny", "down_policy": "extend-cache",
                "enable_token_persistence": False,
                "tokens": {"initial_management": seed["management"], "agent": seed["agent"]["secret"]}},
        "log_level": "INFO",
    }


def initialize(env, state, run):
    certificate(state, run, "consul", ())
    seed = _seed(state / "consul-secrets.json")
    _write(state / "consul.json", json.dumps(server_configuration(seed), indent=2) + "\n")
    _write(state / "consul-provision.json", json.dumps({role: seed[role] for role in ROLES}, indent=2) + "\n")
    _write(state / "consul-management.token", seed["management"] + "\n")
    _write(state / "consul-registrar.token", seed["registrar"]["secret"] + "\n")
    _write(state / "consul-ssr.token", seed["ssr"]["secret"] + "\n")
    targets = state / "discovery-targets"
    if not targets.is_dir():
        # The registrar reads this directory; the operator adds or removes one file per instance.
        targets.mkdir(mode=0o755)
        for name in ELIGIBLE:
            (targets / name).write_text("inscribed\n")
            (targets / name).chmod(0o644)
    targets.chmod(0o755)
    return env
