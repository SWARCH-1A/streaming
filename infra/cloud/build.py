#!/usr/bin/env python3
"""Publish candidate images even when EC2 quota blocks the complete runtime topology."""
import argparse
import json
from pathlib import Path
import shlex

from deploy import Nodes, REMOTE, STATE
from registry import aws, build_publish


class Builder(Nodes):
    def __init__(self, host, key, known_hosts):
        self.inventory = {"builder": {"public_ip": host}}
        self.topology = {"builder": "builder"}
        self.aliases = {}
        self.control = str(Path.home()/'.ssh/vault-tv-p4')
        self.base = ["ssh", "-i", str(key), "-o", "StrictHostKeyChecking=accept-new",
                     "-o", "UserKnownHostsFile=" + str(known_hosts), "-o", "ConnectTimeout=10",
                     "-o", "ServerAliveInterval=30", "-o", "LogLevel=ERROR"]

    def compose(self, node, args, **options):
        return self.ssh(node, f"cd {REMOTE} && docker compose --env-file {STATE}/environment.env "
                             f"-p streaming-local -f compose.yaml -f infra/broker/compose.yaml "
                             f"-f infra/audit/compose.yaml {args}", **options)

    def model(self):
        return json.loads(self.compose("builder", "--profile cold-spare config --format json"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True)
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--known-hosts", type=Path, required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--profile", default="vault-tv-terraform")
    parser.add_argument("--region", default="us-east-2")
    args = parser.parse_args()
    n = Builder(args.host, args.key, args.known_hosts)
    sha = n.ssh("builder", f"git -C {REMOTE} rev-parse HEAD").strip()
    if sha != args.sha:
        parser.error("The builder must already be checked out at the exact --sha")
    config = {"profile": args.profile, "region": args.region}
    items = aws(config, "ecr", "describe-repositories")["repositories"]
    repositories = {item["repositoryName"].removeprefix("vault-tv/p4/"): item["repositoryUri"]
                    for item in items if item["repositoryName"].startswith("vault-tv/p4/")}
    build_publish(n, repositories, config)


if __name__ == "__main__":
    main()
