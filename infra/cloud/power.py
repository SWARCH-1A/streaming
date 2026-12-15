#!/usr/bin/env python3
"""Start/stop only this Terraform installation; start verifies health and arms a six-hour stop."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import ipaddress
from pathlib import Path
import subprocess
import time
from urllib.request import urlopen

from deploy import AWS, HERE, Nodes, load, log, stage_check, stage_networks, stage_state, stage_swarm, stage_up, terraform_output


def ec2(action, ids):
    config = terraform_output("aws")
    subprocess.run([AWS, "ec2", action, "--profile", config["profile"], "--region", config["region"],
                    "--instance-ids", *ids, "--no-cli-pager", "--output", "json"], check=True,
                   stdout=subprocess.DEVNULL)


def refresh_operator_access():
    """Keep the operator's current /32 in the owned SSH rule and private tfvars."""
    with urlopen("https://checkip.amazonaws.com", timeout=10) as response:
        address = str(ipaddress.IPv4Address(response.read().decode().strip())) + "/32"
    path = HERE / "terraform/terraform.tfvars.json"
    if not path.is_file():
        log("No JSON tfvars: keep admin_cidrs current in your operator tfvars")
        return
    values = json.loads(path.read_text())
    if address in values.get("admin_cidrs", []):
        return
    config = terraform_output("aws")
    result = subprocess.run([AWS, "ec2", "authorize-security-group-ingress", "--group-id", terraform_output("node_security_group"),
                             "--protocol", "tcp", "--port", "22", "--cidr", address, "--profile", config["profile"],
                             "--region", config["region"], "--no-cli-pager"], capture_output=True, text=True)
    if result.returncode and "InvalidPermission.Duplicate" not in result.stderr:
        raise RuntimeError("Cannot authorize the current operator IP for SSH")
    values.setdefault("admin_cidrs", []).append(address)
    temporary = path.with_suffix(".next")
    temporary.write_text(json.dumps(values, indent=2) + "\n")
    temporary.chmod(0o600)
    temporary.replace(path)
    log("Current operator /32 authorized for SSH; original operator grants preserved")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "stop", "status"))
    parser.add_argument("--key", default=str(HERE / ".state/operator"))
    parser.add_argument("--known-hosts", default=str(HERE / ".state/known_hosts"))
    parser.add_argument("--ca-out", type=Path, default=HERE / ".state/ca.crt")
    args = parser.parse_args()
    topology, inventory, _ = load(allow_down=True)
    if args.action == "status":
        print(json.dumps({name: {"state": value["state"], "public_ip": value["public_ip"]}
                          for name, value in inventory.items()}, indent=2))
        return
    ids = [value["id"] for value in inventory.values()]
    if args.action == "stop":
        ec2("stop-instances", ids)
        log("Stop requested; disks, CA, data, images and entry Elastic IPs are retained")
        return
    refresh_operator_access()
    if any(value["state"] == "stopping" for value in inventory.values()):
        raise SystemExit("Wait until the previous stop completes before starting")
    start_ids = [value["id"] for value in inventory.values() if value["state"] == "stopped"]
    if start_ids:
        ec2("start-instances", start_ids)
    deadline = time.monotonic() + 300
    while any(value["state"] != "running" for value in inventory.values()):
        if time.monotonic() > deadline:
            raise SystemExit("EC2 start exceeded five minutes; inspect power.py status")
        time.sleep(5)
        _, inventory, _ = load(allow_down=True)
    n = Nodes(args.key, args.known_hosts)

    def ready(node):
        deadline = time.monotonic() + 900
        while True:
            try:
                out = n.ssh(node, "test -f /var/lib/vault-node-ready && docker info >/dev/null && echo ready",
                            timeout=20, label="boot readiness")
                if out.strip() == "ready":
                    break
            except RuntimeError:
                pass
            if time.monotonic() > deadline:
                raise RuntimeError(f"{node} did not become ready")
            time.sleep(5)
        n.ssh(node, "sudo shutdown -c 2>/dev/null || true; sudo shutdown -h +360", label="six-hour stop")
        return "ready; automatic stop in six hours"

    for node, result in n.each(ready).items():
        log(f"{node}: {result}")
    stage_swarm(n)
    stage_networks(n)
    from public_tls import ensure_certificates
    ensure_certificates(n)
    stage_state(n)
    stage_up(n)
    stage_check(n, args.ca_out)
    log("Start verified; use power.py stop after the session to stop earlier")


if __name__ == "__main__":
    main()
