#!/usr/bin/env python3
"""Exercise a disposable three-node RabbitMQ cluster and reconcile WAF events in Audit."""
from datetime import datetime, timezone
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
IMAGE_RABBIT = "rabbitmq:4.3.7-management@sha256:79fb281ef7e0a15e3c5e0e12e66e944cebbf14a129493ef464369abd2c48d01a"
NODES = {"rabbit@broker": "broker-1", "rabbit@broker-2": "broker-2", "rabbit@broker-3": "broker-3"}


CLIENT = r'''import json, os, ssl, sys, time, urllib.parse, urllib.request, uuid
import pika

URL = os.environ["AUDIT_URL"]
TOKEN = os.environ["AUDIT_QUERY_TOKEN"]

def query(request_id):
    address = URL + "/internal/audit/events?" + urllib.parse.urlencode({"requestId": request_id})
    request = urllib.request.Request(address, headers={"X-Service-Name": "core", "X-Service-Token": TOKEN,
                                                        "X-Audit-Actor": "c5_recovery_test"})
    with urllib.request.urlopen(request, timeout=3) as response:
        return json.load(response)["items"]

def ready():
    with urllib.request.urlopen(URL + "/readyz", timeout=3) as response:
        if response.status != 200:
            raise RuntimeError("not ready")
    print("READY")

def publish(phase, count, timeout):
    context = ssl.create_default_context(cafile="/fixture/ca.crt")
    deadline = time.monotonic() + timeout
    events = []
    for number in range(count):
        event_id = str(uuid.uuid4())
        correlation = "c5-" + phase + "-" + str(number) + "-" + event_id[:8]
        body = json.dumps({"eventId": event_id, "eventType": "security.audit.waf.v1", "schemaVersion": 1,
                           "producer": "waf", "aggregateId": "audit:" + event_id, "sequence": 1,
                           "occurredAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                           "correlationId": correlation,
                           "payload": {"actorId": None, "action": "WAF_BLOCK", "targetType": "ROUTE",
                                       "targetId": "c5_test_route", "outcome": "DENIED", "reasonCode": "RECOVERY_TEST"}},
                          separators=(",", ":")).encode()
        attempts = 0
        duplicate_confirmed = False
        while True:
            attempts += 1
            connection = None
            try:
                parameters = pika.URLParameters(os.environ["BROKER_URL"])
                parameters.ssl_options = pika.SSLOptions(context, "broker")
                parameters.socket_timeout = 3
                parameters.connection_attempts = 1
                connection = pika.BlockingConnection(parameters)
                channel = connection.channel()
                channel.confirm_delivery()
                # BlockingChannel returns None on ACK and raises NackError/UnroutableError otherwise.
                channel.basic_publish(exchange="p2.events", routing_key="security.audit.waf.v1",
                                      body=body, mandatory=True,
                                      properties=pika.BasicProperties(content_type="application/json",
                                          delivery_mode=2, message_id=event_id))
                # Exercise a producer retry with the same stable ID and body; Audit must deduplicate it.
                if number == 0 and attempts == 1:
                    channel.basic_publish(exchange="p2.events", routing_key="security.audit.waf.v1",
                                          body=body, mandatory=True,
                                          properties=pika.BasicProperties(content_type="application/json",
                                              delivery_mode=2, message_id=event_id))
                    duplicate_confirmed = True
                events.append({"eventId": event_id, "correlationId": correlation, "confirmed": True,
                               "publish_attempts": attempts, "duplicate_publish": duplicate_confirmed})
                connection.close()
                break
            except Exception:
                if connection is not None:
                    try: connection.close()
                    except Exception: pass
                if time.monotonic() >= deadline:
                    raise RuntimeError("publish confirmation timed out")
                time.sleep(0.5)
        if time.monotonic() >= deadline:
            raise RuntimeError("publish phase timed out")
    print(json.dumps({"events": events}))

def wait_for(records, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found, duplicate_rows = [], 0
        for record in records:
            matches = [item["event"] for item in query(record["correlationId"])
                       if item["event"]["eventId"] == record["eventId"]]
            if len(matches) > 1:
                duplicate_rows += len(matches) - 1
            found.extend(item["eventId"] for item in matches)
        if len(found) == len(records):
            print(json.dumps({"complete": True, "event_ids": sorted(found), "duplicate_rows": duplicate_rows,
                              "count": len(found)}))
            return
        time.sleep(0.4)
    print(json.dumps({"complete": False, "event_ids": sorted(found), "duplicate_rows": duplicate_rows,
                      "count": len(found)}))

action = sys.argv[1]
if action == "ready": ready()
elif action == "publish": publish(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
elif action == "wait": wait_for(json.loads(sys.argv[2]), int(sys.argv[3]))
else: raise SystemExit("unknown action")
'''


DIST_TLS = "-proto_dist inet_tls -ssl_dist_optfile /etc/rabbitmq/inter-node-tls.conf"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Write sanitized JSON test evidence to this path")
    parser.add_argument("--events-per-phase", type=int, default=5, choices=range(2, 21))
    args = parser.parse_args()

    project = "c5-rabbit-" + secrets.token_hex(5)
    state = Path(tempfile.mkdtemp(prefix=project + "-"))
    state.chmod(0o700)
    shared = state / "shared"
    shared.mkdir(mode=0o755)
    log_path = state / "diagnostics.log"
    containers, networks, volumes, images = [], [], [], []
    successful = False

    def run(command, *, check=True, timeout=180, cwd=ROOT):
        result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        with log_path.open("a", encoding="utf-8") as target:
            target.write(result.stdout + result.stderr)
        log_path.chmod(0o600)
        if check and result.returncode:
            raise RuntimeError(f"{Path(command[0]).name} failed ({result.returncode}); private diagnostics: {log_path}")
        return result

    def start(name, image, *, network, hostname=None, aliases=(), environment=None, mounts=(), command=(), user=None):
        container = project + "-" + name
        args = ["docker", "run", "-d", "--name", container, "--network", network]
        if user:
            args += ["--user", user]
        if hostname:
            args += ["--hostname", hostname]
        for alias in aliases:
            args += ["--network-alias", alias]
        for key, value in (environment or {}).items():
            args += ["-e", key + "=" + value]
        for mount in mounts:
            args += ["--mount", mount]
        run([*args, image, *command])
        containers.append(container)
        return container

    def node_command(container, *command):
        return run(["docker", "exec", "--user", "rabbitmq", container, *command], timeout=40).stdout

    def cluster_members(container):
        raw = node_command(container, "rabbitmq-diagnostics", "-q", "cluster_status")
        section = raw.split("Running Nodes", 1)[1] if "Running Nodes" in raw else ""
        section = re.split(r"\n\s*(?:Versions|Maintenance status|Feature flags|Cluster uptime)", section, maxsplit=1)[0]
        return set(re.findall(r"rabbit@[A-Za-z0-9._-]+", section))

    def queue_rows(container):
        raw = node_command(container, "rabbitmqctl", "-q", "list_queues", "-p", "streaming-p2",
                           "name", "type", "leader", "members", "messages_ready", "messages_unacknowledged",
                           "--formatter", "json")
        return json.loads(raw)

    def wait_until(predicate, label, seconds=90):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            try:
                value = predicate()
                if value:
                    return value
            except (OSError, RuntimeError, ValueError, json.JSONDecodeError):
                pass
            time.sleep(0.5)
        raise RuntimeError("Timeout: " + label)

    password = secrets.token_urlsafe(36)
    writer, reader = secrets.token_urlsafe(36), secrets.token_urlsafe(36)
    query_token, cookie = secrets.token_urlsafe(36), secrets.token_urlsafe(48)
    roles = ("streaming", "core", "chat", "vod", "notifications", "recovery-email", "audit", "waf", "operator")
    passwords = {role: secrets.token_urlsafe(36) for role in roles}
    image_ops, image_audit = project + "-ops", project + "-audit"
    client_env = {"AUDIT_URL": "http://audit:8096", "AUDIT_QUERY_TOKEN": query_token,
                  "BROKER_URL": f"amqps://waf:{passwords['waf']}@broker:5671/streaming-p2?heartbeat=30"}

    try:
        spec = importlib.util.spec_from_file_location("cluster_topology", HERE / "topology.py")
        topology = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(topology)
        definitions = state / "broker-definitions.json"
        definitions.write_text(json.dumps(topology.definitions(passwords)), encoding="utf-8")
        shutil.copyfile(HERE / "rabbitmq-cluster.conf", shared / "rabbitmq.conf")
        run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.crt",
             "-days", "2", "-sha256", "-subj", "/CN=Disposable RabbitMQ Cluster CA"], cwd=state)
        run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", "broker.key", "-out", "broker.csr",
             "-subj", "/CN=broker"], cwd=state)
        (state / "broker.ext").write_text("subjectAltName=DNS:broker,DNS:broker-1,DNS:broker-2,DNS:broker-3\n"
                                           "extendedKeyUsage=serverAuth\n", encoding="utf-8")
        run(["openssl", "x509", "-req", "-in", "broker.csr", "-CA", "ca.crt", "-CAkey", "ca.key",
             "-CAcreateserial", "-out", "broker.crt", "-days", "2", "-sha256", "-extfile", "broker.ext"], cwd=state)
        run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", "broker-node.key", "-out", "broker-node.csr",
             "-subj", "/CN=broker"], cwd=state)
        (state / "broker-node.ext").write_text("subjectAltName=DNS:broker,DNS:broker-2,DNS:broker-3\n"
                                                "extendedKeyUsage=serverAuth,clientAuth\n", encoding="utf-8")
        run(["openssl", "x509", "-req", "-in", "broker-node.csr", "-CA", "ca.crt", "-CAkey", "ca.key",
             "-CAcreateserial", "-out", "broker-node.crt", "-days", "2", "-sha256", "-extfile", "broker-node.ext"],
            cwd=state)
        shutil.copyfile(HERE / "inter-node-tls.conf", shared / "inter-node-tls.conf")
        (shared / "inter-node-tls.conf").chmod(0o644)
        for filename in ("ca.crt", "broker.crt", "broker.key", "broker-node.crt", "broker-node.key"):
            shutil.copyfile(state / filename, shared / filename)
            (shared / filename).chmod(0o644)
        for filename in ("rabbitmq.conf",):
            (shared / filename).chmod(0o644)
        shutil.copyfile(definitions, shared / "broker-definitions.json")
        (shared / "broker-definitions.json").chmod(0o644)
        client_file = state / "client.py"
        client_file.write_text(CLIENT, encoding="utf-8")
        client_file.chmod(0o644)

        run(["docker", "build", "-q", "-t", image_ops, "-f", str(HERE / "Dockerfile.operator"), str(HERE)], timeout=600)
        images.append(image_ops)
        run(["docker", "build", "-q", "-t", image_audit, "services/audit"], timeout=900)
        images.append(image_audit)
        network_subnets = {"-cluster": "10.253.80.0/24", "-apps": "10.253.81.0/24", "-audit-data": "10.253.82.0/24"}
        for suffix, subnet in network_subnets.items():
            run(["docker", "network", "create", "--internal", "--subnet", subnet, project + suffix])
            networks.append(project + suffix)

        for index in (1, 2, 3):
            name = f"broker-{index}"
            volume = project + f"-data-{index}"
            volumes.append(volume)
            start(name, IMAGE_RABBIT, network=project + "-cluster", hostname="broker" if index == 1 else name,
                  aliases=(("broker", "broker-1") if index == 1 else (name,)),
                  environment={"RABBITMQ_NODENAME": "rabbit@" + ("broker" if index == 1 else name),
                               "RABBITMQ_ERLANG_COOKIE": cookie,
                               "RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS": DIST_TLS, "RABBITMQ_CTL_ERL_ARGS": DIST_TLS},
                  mounts=(f"type=bind,source={shared},target=/run/secrets,readonly",
                          f"type=bind,source={shared / 'rabbitmq.conf'},target=/etc/rabbitmq/rabbitmq.conf,readonly",
                          f"type=bind,source={shared / 'inter-node-tls.conf'},target=/etc/rabbitmq/inter-node-tls.conf,readonly",
                          f"type=volume,source={volume},target=/var/lib/rabbitmq"), user="rabbitmq")

        start("broker-lb", "haproxy:3.2-alpine", network=project + "-cluster", hostname="broker-lb",
              aliases=("broker-lb",), mounts=(f"type=bind,source={HERE / 'haproxy.cfg'},"
                                               "target=/usr/local/etc/haproxy/haproxy.cfg,readonly",))
        run(["docker", "network", "connect", "--alias", "broker", project + "-apps", project + "-broker-lb"])

        node_names = [project + f"-broker-{index}" for index in (1, 2, 3)]
        wait_until(lambda: all(run(["docker", "exec", name, "rabbitmq-diagnostics", "-q", "check_running"],
                                   check=False, timeout=20).returncode == 0 for name in node_names),
                   "RabbitMQ nodes", 180)
        initial_members = wait_until(lambda: (members if len(members := cluster_members(node_names[0])) == 3 else None),
                                     "three-node membership", 120)
        node_command(node_names[0], "rabbitmqctl", "import_definitions", "/run/secrets/broker-definitions.json")
        for node in ("rabbit@broker-2", "rabbit@broker-3"):
            node_command(node_names[0], "rabbitmq-queues", "grow", node, "all", "--vhost-pattern", "^streaming-p2$")

        def healthy_queues(container):
            rows = queue_rows(container)
            return rows if rows and all(row.get("type") == "quorum" and row.get("leader") and
                                        len(row.get("members", [])) == 3 for row in rows) else None

        initial_queues = wait_until(lambda: healthy_queues(node_names[0]), "three-member quorum queues", 120)
        audit_queue = next(row for row in initial_queues if row["name"] == "audit.waf")
        failed_leader = audit_queue["leader"]
        failed_container = project + "-" + NODES[failed_leader]

        db = start("audit-db", "postgres:18-alpine", network=project + "-audit-data", aliases=("audit-db",),
                   environment={"POSTGRES_DB": "audit", "POSTGRES_USER": "audit_owner", "POSTGRES_PASSWORD": password,
                                "AUDIT_WRITER_DB_PASSWORD": writer, "AUDIT_READER_DB_PASSWORD": reader},
                   mounts=(f"type=bind,source={ROOT / 'infra/audit/schema.sql'},"
                           "target=/docker-entrypoint-initdb.d/10-audit.sql,readonly",))
        wait_until(lambda: (ready := run(["docker", "exec", db, "sh", "-c",
                                          'PGPASSWORD="$POSTGRES_PASSWORD" psql -h 127.0.0.1 -U "$POSTGRES_USER" '
                                          '-d "$POSTGRES_DB" -tAc "SELECT 1"'],
                                         check=False, timeout=10)).returncode == 0 and ready.stdout.strip() == "1",
                   "Audit PostgreSQL", 90)
        # Start Audit on its database network so it can open PostgreSQL before its process boots;
        # then attach its separate broker/client network while consumers retry their connection.
        audit = start("audit", image_audit, network=project + "-audit-data",
                      environment={"AUDIT_WRITER_DATABASE_URL": f"postgres://audit_writer:{writer}@audit-db:5432/audit?sslmode=disable",
                                   "AUDIT_READER_DATABASE_URL": f"postgres://audit_reader:{reader}@audit-db:5432/audit?sslmode=disable",
                                   "AUDIT_QUERY_TOKEN": query_token,
                                   "AUDIT_BROKER_URL": f"amqps://audit:{passwords['audit']}@broker:5671/streaming-p2?heartbeat=30",
                                   "AUDIT_BROKER_CA_FILE": "/fixture/ca.crt", "AUDIT_DEVELOPMENT_HTTP": "true"},
                      mounts=(f"type=bind,source={shared / 'ca.crt'},target=/fixture/ca.crt,readonly",))
        run(["docker", "network", "connect", "--alias", "audit", project + "-apps", audit])
        def client(*client_args, check=True, timeout=45):
            command = ["docker", "run", "--rm", "--network", project + "-apps",
                       "--mount", f"type=bind,source={shared / 'ca.crt'},target=/fixture/ca.crt,readonly",
                       "--mount", f"type=bind,source={client_file},target=/client.py,readonly"]
            for key, value in client_env.items():
                command += ["-e", key + "=" + value]
            command += ["--entrypoint", "python", image_ops, "/client.py", *client_args]
            return run(command, check=check, timeout=timeout).stdout.strip()

        wait_until(lambda: client("ready", check=False) == "READY", "Audit readiness", 120)

        def publish_phase(phase):
            return json.loads(client("publish", phase, str(args.events_per_phase), "60", timeout=75))

        def await_audit(records, timeout=30):
            return json.loads(client("wait", json.dumps(records), str(timeout), timeout=timeout + 15))

        before = publish_phase("before")
        before_audit = await_audit(before["events"])
        if not before_audit["complete"]:
            raise RuntimeError("Audit did not persist every confirmed event before leader loss")

        failure_started = time.monotonic()
        run(["docker", "kill", "--signal", "KILL", failed_container])
        survivor_nodes = [project + "-" + name for node, name in NODES.items() if node != failed_leader]
        remaining_members = wait_until(lambda: (members if len(members := cluster_members(survivor_nodes[0])) == 2 else None),
                                       "two-node majority", 60)
        new_leader = wait_until(lambda: (leader if (rows := queue_rows(survivor_nodes[0])) and
                                                    (leader := next((row["leader"] for row in rows if row["name"] == "audit.waf"), None))
                                                    and leader in set(remaining_members) else None),
                                "quorum leader election", 45)
        during = publish_phase("during")
        during_audit = await_audit(during["events"], timeout=25)
        recovery_ms = round((time.monotonic() - failure_started) * 1000, 1)
        if not during_audit["complete"]:
            raise RuntimeError("Audit did not persist every event during the majority window")
        if recovery_ms > 30000:
            raise RuntimeError(f"Majority publish and Audit drain exceeded 30 seconds ({recovery_ms:.1f} ms)")

        run(["docker", "start", failed_container])
        recovered_members = wait_until(lambda: (members if len(members := cluster_members(node_names[0])) == 3 else None),
                                       "three-node membership restoration", 150)
        recovered_queues = wait_until(lambda: healthy_queues(node_names[0]), "three queue replicas restored", 150)
        after = publish_phase("after")
        after_audit = await_audit(after["events"])
        if not after_audit["complete"]:
            raise RuntimeError("Audit did not persist every confirmed event after node recovery")

        all_records = before["events"] + during["events"] + after["events"]
        all_audit = await_audit(all_records)
        confirmed = {record["eventId"] for record in all_records if record["confirmed"]}
        audited = set(all_audit["event_ids"])
        if not all_audit["complete"] or confirmed != audited or all_audit["duplicate_rows"]:
            raise RuntimeError("Producer-confirmed IDs and Audit records did not reconcile exactly")
        final_queue = next(row for row in recovered_queues if row["name"] == "audit.waf")
        if final_queue["messages_ready"] or final_queue["messages_unacknowledged"]:
            raise RuntimeError("Confirmed Audit messages did not drain after node recovery")

        result = {
            "test": "rabbitmq-three-node-leader-recovery",
            "created_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "topology": {"members": 3, "internal_network": True, "individual_data_volumes": True,
                         "physical_hosts": 1, "failure_scope": "logical container/node",
                         "events": "synthetic WAF fixtures through the real Audit consumer"},
            "initial": {"members": sorted(initial_members), "queue": "audit.waf", "type": audit_queue["type"],
                        "leader": failed_leader, "replicas": len(audit_queue["members"])},
            "failure": {"node": failed_leader, "remaining_members": sorted(remaining_members),
                        "new_leader": new_leader, "all_during_events_confirmed_and_audited_ms": recovery_ms,
                        "within_30s": True},
            "recovery": {"members": sorted(recovered_members), "queue_replicas": len(final_queue["members"]),
                         "ready": final_queue["messages_ready"], "unacknowledged": final_queue["messages_unacknowledged"]},
            "events": {"confirmed": len(confirmed), "audited": len(audited), "missing": sorted(confirmed - audited),
                       "duplicate_rows": all_audit["duplicate_rows"], "ids": sorted(confirmed),
                       "by_phase": {"before": len(before["events"]), "during": len(during["events"]),
                                    "after": len(after["events"])},
                       "retry_same_id_confirmed": any(event["duplicate_publish"] for event in all_records)},
            "result": "PASS",
        }
        successful = True
        print(json.dumps(result, indent=2), flush=True)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    finally:
        if not successful:
            for name in (project + "-broker-1", project + "-broker-2", project + "-broker-3", project + "-broker-lb",
                         project + "-audit", project + "-audit-db"):
                run(["docker", "logs", name], check=False, timeout=30)
        cleanup_ok = True
        for name in reversed(containers):
            cleanup_ok &= run(["docker", "rm", "-f", name], check=False, timeout=30).returncode == 0
        for name in reversed(volumes):
            cleanup_ok &= run(["docker", "volume", "rm", name], check=False, timeout=30).returncode == 0
        for name in reversed(networks):
            cleanup_ok &= run(["docker", "network", "rm", name], check=False, timeout=30).returncode == 0
        for name in reversed(images):
            cleanup_ok &= run(["docker", "image", "rm", name], check=False, timeout=30).returncode == 0
        if successful and cleanup_ok:
            shutil.rmtree(state)
        else:
            print(f"Private diagnostics retained at {log_path}", flush=True)
        if successful and not cleanup_ok:
            raise RuntimeError("Disposable cluster cleanup failed; inspect private diagnostics")


if __name__ == "__main__":
    main()
