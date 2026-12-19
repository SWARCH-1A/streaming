#!/usr/bin/env python3
"""Rebuild the operator files of an existing installation from AWS, without the Terraform state.

Use it when the checkout that ran `terraform apply` is not available. It reads EC2, EIP,
security groups and ECR, creates a new operator key and installs it on the running nodes
through EC2 Instance Connect. Terraform keeps owning the infrastructure: this script does not
create or delete resources; it only adds the operator's /32 to the SSH rule.

    python3 infra/cloud/recover_operator.py outputs   # inventory -> .state/outputs.json
    python3 infra/cloud/recover_operator.py key       # new key + install it on running nodes
    python3 infra/cloud/recover_operator.py images    # .state/images.json from ECR (nodes running)
    python3 infra/cloud/recover_operator.py allow --cidr 203.0.113.10 --name ana   # teammate SSH
    python3 infra/cloud/recover_operator.py kit --output ~/vault-tv-kit.zip        # files to share
"""
import argparse
import ipaddress
import json
import os
from pathlib import Path
import subprocess
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
STATE = HERE / ".state"
OUTPUTS = STATE / "outputs.json"
TOPOLOGY = json.loads((HERE / "topology.json").read_text())


def aws(profile, region, *args):
    result = subprocess.run(["aws", *args, "--profile", profile, "--region", region, "--no-cli-pager",
                             "--output", "json"], capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "aws failed")
    return json.loads(result.stdout or "{}")


def outputs(args):
    tag = ["Name=tag:Installation,Values=" + args.installation]
    reservations = aws(args.profile, args.region, "ec2", "describe-instances", "--filters", *tag,
                       "Name=instance-state-name,Values=pending,running,stopping,stopped")["Reservations"]
    instances = {}
    for reservation in reservations:
        for instance in reservation["Instances"]:
            role = next(t["Value"] for t in instance.get("Tags", []) if t["Key"] == "Role")
            if role in instances:
                raise SystemExit(f"Two instances with role {role}; refusing to guess")
            instances[role] = instance
    if set(instances) != set(TOPOLOGY["nodes"]):
        raise SystemExit(f"Roles {sorted(instances)} differ from topology.json")
    eips = {a["InstanceId"]: a for a in aws(args.profile, args.region, "ec2", "describe-addresses")["Addresses"]
            if a.get("InstanceId")}
    groups = {g["GroupName"]: g["GroupId"] for g in aws(
        args.profile, args.region, "ec2", "describe-security-groups",
        "--filters", f"Name=group-name,Values={args.installation}-*")["SecurityGroups"]}
    nodes = {}
    for role, instance in instances.items():
        eip = eips.get(instance["InstanceId"])
        nodes[role] = {
            "id": instance["InstanceId"], "private_ip": instance["PrivateIpAddress"],
            "public_ip": eip["PublicIp"] if eip else instance.get("PublicIpAddress"),
            "public_dns": instance.get("PublicDnsName"),
            # Entry nodes keep an Elastic IP; the others get a fresh address on each start.
            "public_host": eip["PublicIp"] if eip else instance.get("PublicDnsName"),
        }
    generator = instances["load-http"]
    secondary = sorted(a["PrivateIpAddress"] for n in generator.get("NetworkInterfaces", [])
                       for a in n.get("PrivateIpAddresses", []) if not a.get("Primary"))
    repos = aws(args.profile, args.region, "ecr", "describe-repositories")["repositories"]
    data = {
        "nodes": nodes,
        "aws": {"profile": args.profile, "region": args.region},
        "node_security_group": groups[f"{args.installation}-nodes"],
        "public_security_groups": {name.removeprefix(args.installation + "-"): gid for name, gid in groups.items()
                                   if name.removeprefix(args.installation + "-") in ("edge", "media")},
        "image_repositories": {r["repositoryName"].removeprefix("vault-tv/p4/"): r["repositoryUri"]
                               for r in repos if r["repositoryName"].startswith("vault-tv/p4/")},
        "generator_client_ips": [generator["PrivateIpAddress"], *secondary],
    }
    STATE.mkdir(mode=0o700, exist_ok=True)
    OUTPUTS.write_text(json.dumps(data, indent=2) + "\n")
    OUTPUTS.chmod(0o600)
    print(f"{OUTPUTS.relative_to(HERE.parents[1])}: {len(nodes)} nodes, "
          f"entries {[k for k, v in nodes.items() if v['public_host'] == v['public_ip'] and k in ('edge', 'media')]}")


def key(args):
    data = json.loads(OUTPUTS.read_text())
    private = STATE / "operator"
    if not private.exists():
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "vault-tv-p4-operator",
                        "-f", str(private)], check=True)
    public = (STATE / "operator.pub").read_text().strip()
    with urlopen("https://checkip.amazonaws.com", timeout=10) as response:
        cidr = str(ipaddress.IPv4Address(response.read().decode().strip())) + "/32"
    result = subprocess.run(["aws", "ec2", "authorize-security-group-ingress", "--group-id", data["node_security_group"],
                             "--ip-permissions", f"IpProtocol=tcp,FromPort=22,ToPort=22,IpRanges=[{{CidrIp={cidr},"
                             "Description=Vault-TV-operador-P4}]", "--profile", args.connect_profile,
                             "--region", data["aws"]["region"], "--no-cli-pager"], capture_output=True, text=True)
    if result.returncode and "InvalidPermission.Duplicate" not in result.stderr:
        raise SystemExit("Cannot authorize SSH from " + cidr + ": " + result.stderr.strip())
    print("SSH allowed from", cidr)
    known = STATE / "known_hosts"
    states = {i["InstanceId"]: i["State"]["Name"] for r in aws(
        args.connect_profile, data["aws"]["region"], "ec2", "describe-instances", "--instance-ids",
        *[n["id"] for n in data["nodes"].values()])["Reservations"] for i in r["Instances"]}
    script = ("umask 077; mkdir -p ~/.ssh; touch ~/.ssh/authorized_keys; "
              f"grep -qxF '{public}' ~/.ssh/authorized_keys || echo '{public}' >> ~/.ssh/authorized_keys; echo ok")
    for role, node in data["nodes"].items():
        if states.get(node["id"]) != "running":
            print(f"{role}: {states.get(node['id'])}, start it and run 'key' again")
            continue
        address = aws(args.connect_profile, data["aws"]["region"], "ec2", "describe-instances", "--instance-ids",
                      node["id"])["Reservations"][0]["Instances"][0]["PublicIpAddress"]
        # Instance Connect accepts the key for 60 s; the session then installs it permanently.
        aws(args.connect_profile, data["aws"]["region"], "ec2-instance-connect", "send-ssh-public-key",
            "--instance-id", node["id"], "--instance-os-user", "ubuntu", "--ssh-public-key", public)
        out = subprocess.run(["ssh", "-i", str(private), "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=10",
                              "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={known}",
                              "-o", f"HostKeyAlias=vault-{node['id']}", f"ubuntu@{address}", script],
                             capture_output=True, text=True, timeout=40)
        print(f"{role}: {out.stdout.strip() or out.stderr.strip()}")


def images(args):
    import sys
    sys.path.insert(0, str(HERE))
    import deploy
    n = deploy.Nodes(str(STATE / "operator"), str(STATE / "known_hosts"))
    builder = n.topology["builder"]
    sha = n.ssh(builder, f"git -C {deploy.REMOTE} rev-parse HEAD").strip()
    data = json.loads(OUTPUTS.read_text())
    manifest = {"source_sha": sha, "images": {}}
    for service, spec in n.model()["services"].items():
        if "build" not in spec:
            continue
        image = spec["image"]
        name = "minio" if image == "streaming-vod-minio" else image.removeprefix("streaming-local-")
        repository = data["image_repositories"][name]
        details = aws(data["aws"]["profile"], data["aws"]["region"], "ecr", "describe-images",
                      "--repository-name", "vault-tv/p4/" + name, "--image-ids", "imageTag=" + sha)["imageDetails"]
        manifest["images"][image] = {"service": service, "tag": repository + ":" + sha,
                                     "digest": repository + "@" + details[0]["imageDigest"]}
    (STATE / "images.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"images.json: {len(manifest['images'])} images at {sha[:12]}")


def allow(args):
    """Open SSH only to one teammate's public IPv4 (/32)."""
    data = json.loads(OUTPUTS.read_text())
    cidr = str(ipaddress.IPv4Network(args.cidr if "/" in args.cidr else args.cidr + "/32"))
    if not cidr.endswith("/32"):
        raise SystemExit("Only a single address (/32) is accepted")
    result = subprocess.run(["aws", "ec2", "authorize-security-group-ingress", "--group-id", data["node_security_group"],
                             "--ip-permissions", f"IpProtocol=tcp,FromPort=22,ToPort=22,IpRanges=[{{CidrIp={cidr},"
                             f"Description=Vault-TV-{args.name}}}]", "--profile", args.connect_profile,
                             "--region", data["aws"]["region"], "--no-cli-pager"], capture_output=True, text=True)
    if result.returncode and "InvalidPermission.Duplicate" not in result.stderr:
        raise SystemExit(result.stderr.strip())
    print(f"SSH allowed from {cidr} ({args.name})")


def kit(args):
    """Zip the files a teammate needs: key, known hosts, inventory, image lock and public CA."""
    import zipfile
    names = ["operator", "operator.pub", "known_hosts", "outputs.json", "images.json", "ca.crt"]
    missing = [n for n in names if not (STATE / n).is_file()]
    if missing:
        raise SystemExit("Missing in .state: " + ", ".join(missing))
    target = Path(args.output).expanduser()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in names:
            archive.write(STATE / name, "infra/cloud/.state/" + name)
    target.chmod(0o600)
    print(f"{target}: unzip it at the root of the streaming checkout, then chmod 600 infra/cloud/.state/operator")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("outputs", "key", "images", "allow", "kit"))
    parser.add_argument("--cidr", help="allow: teammate public IPv4")
    parser.add_argument("--name", default="integrante", help="allow: label for the rule")
    parser.add_argument("--output", default="vault-tv-kit.zip", help="kit: zip to create")
    parser.add_argument("--installation", default="vault-tv-p4-perf-20261214")
    parser.add_argument("--profile", default=os.environ.get("AWS_PROFILE", "vault-tv-terraform"),
                        help="profile written to outputs.json and used by power.py/deploy.py")
    parser.add_argument("--connect-profile", default="vault-tv",
                        help="profile allowed to use EC2 Instance Connect and edit the SSH rule")
    parser.add_argument("--region", default="us-east-2")
    args = parser.parse_args()
    if args.action == "allow" and not args.cidr:
        parser.error("allow needs --cidr")
    {"outputs": outputs, "key": key, "images": images, "allow": allow, "kit": kit}[args.action](args)


if __name__ == "__main__":
    main()
