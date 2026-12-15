#!/usr/bin/env python3
"""Issue six-day IP certificates; open ACME port 80 only for the challenge, then close it."""
import json
import subprocess
import time

from deploy import AWS, HERE, Nodes, STATE, terraform_output


def ec2(config, *args):
    result = subprocess.run([AWS, "ec2", *args, "--profile", config["profile"], "--region", config["region"],
                             "--output", "json", "--no-cli-pager"], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("ACME security group operation failed: " + result.stderr.strip())
    return json.loads(result.stdout) if result.stdout.strip() else {}


def ensure_certificates(n):
    config = terraform_output("aws")
    groups = terraform_output("public_security_groups")
    changed = False
    for node, basename in (("edge", "public"), ("media", "media-public")):
        ip = n.inventory[node]["public_ip"]
        check = (f"test -f {STATE}/{basename}.json && openssl x509 -in {STATE}/{basename}.crt "
                 f"-noout -checkip {ip} -checkend 43200 >/dev/null 2>&1 && echo valid")
        if n.ssh(n.manager, check, label="certificate validity", check=False).strip() == "valid":
            continue
        rule = ec2(config, "authorize-security-group-ingress", "--group-id", groups[node],
                   "--protocol", "tcp", "--port", "80", "--cidr", "0.0.0.0/0")
        ids = [item["SecurityGroupRuleId"] for item in rule["SecurityGroupRules"]]
        try:
            n.ssh(node, "sudo docker run --rm -p 80:80 -v /opt/vault/letsencrypt:/etc/letsencrypt "
                        "certbot/certbot:v5.4.0 certonly --standalone --non-interactive --agree-tos "
                        f"--register-unsafely-without-email --preferred-profile shortlived --ip-address {ip} "
                        f"--cert-name {ip}", timeout=600, label="issue IP certificate")
        finally:
            ec2(config, "revoke-security-group-ingress", "--group-id", groups[node],
                "--security-group-rule-ids", *ids)
        for source, suffix in (("fullchain.pem", "crt"), ("privkey.pem", "key")):
            content = n.ssh(node, f"sudo cat /opt/vault/letsencrypt/live/{ip}/{source}", label="read issued certificate")
            n.ssh(n.manager, f"umask 022; cat > {STATE}/{basename}.{suffix}", stdin=content,
                  label="store issued certificate")
        n.ssh(n.manager, f"umask 077; cat > {STATE}/{basename}.json", stdin=json.dumps({"ip": ip, "issued_at": time.time()}))
        print(f"Trusted IP certificate installed for {node}: {ip}", flush=True)
        changed = True
    return changed


if __name__ == "__main__":
    ensure_certificates(Nodes(str(HERE / ".state/operator"), str(HERE / ".state/known_hosts")))
