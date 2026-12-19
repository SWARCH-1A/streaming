"""Render the MediaMTX pool for an existing Kubernetes installation of Vault TV."""

import argparse
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
NAME = "media-origin"
SELECTOR = {"app.kubernetes.io/name": NAME}
SCALER = NAME + "-scaler"
INGEST = "media-ingest"

INIT = """import hashlib
import hmac
import os
from pathlib import Path

node = os.environ["POD_NAME"]
secret = os.environ["MEDIA_AUTH_TOKEN"].encode()
token = hmac.new(secret, f"vault-tv/media-origin/v1:{node}".encode(), hashlib.sha256).hexdigest()
url = os.environ["MEDIA_AUTH_ENDPOINT"].replace("https://", f"https://mediamtx:{token}@", 1)
file = Path("/run/origin/auth-url")
file.write_text(f"{url}/{node}")
file.chmod(0o600)
"""


def resource(kind, name, spec=None, *, version="v1", **fields):
    item = {"apiVersion": version, "kind": kind, "metadata": {"name": name}, **fields}
    if spec is not None:
        item["spec"] = spec
    return item


def env(name, value):
    return {"name": name, "value": str(value)}


def secret_env(name, secret, key=None):
    return {"name": name, "valueFrom": {"secretKeyRef": {"name": secret, "key": key or name}}}


def port(name, number):
    return {"name": name, "port": number, "targetPort": name, "protocol": "TCP"}


def mount(name, path, read_only=True):
    return {"name": name, "mountPath": path, "readOnly": read_only}


def volume(volume_name, kind, **options):
    return {"name": volume_name, kind: options}


def pod_container(name, image, environment, mounts, **fields):
    return {
        "name": name, "image": image,
        "env": environment, "volumeMounts": mounts,
        "securityContext": {
            "allowPrivilegeEscalation": False, "readOnlyRootFilesystem": True,
            "capabilities": {"drop": ["ALL"]},
        },
        **fields,
    }


def pod_security():
    return {
        "runAsNonRoot": True, "runAsUser": 10001, "runAsGroup": 10001,
        "fsGroup": 10001, "seccompProfile": {"type": "RuntimeDefault"},
    }


def haproxy_config(ids, private, capacity, socket_path="/run/router/admin.sock"):
    config = """global
    stats socket {socket_path} mode 660 level admin
defaults
    mode tcp
    timeout connect 3s
    timeout client 45s
    timeout server 45s
    timeout queue 15s
resolvers cluster
    parse-resolv-conf
    hold valid 2s
    hold nx 2s
    hold obsolete 2s
frontend ingest
    bind :1936
    default_backend origins
frontend health
    mode http
    bind :1937
    acl has_origins nbsrv(origins) gt 0
    http-request return status 200 if has_origins
    http-request return status 503
backend origins
    balance leastconn
    option redispatch
""".format(socket_path=socket_path)
    return config + "".join(
        f"    server {node} {node}.{private}:1936 check inter 2s rise 1 fall 2 "
        f"maxconn {capacity} resolvers cluster init-addr none disabled\n"
        for node in ids
    )


def resources(args):
    ids = [f"{NAME}-{i}" for i in range(args.maximum)]
    private = f"{NAME}.{args.namespace}.svc.{args.cluster_domain}"
    inventory = [
        {
            "id": node,
            "controlUrl": f"https://{node}.{private}:9997",
            "hlsUrl": f"https://{node}.{private}:8888",
            "capacity": args.capacity,
        }
        for node in ids
    ]
    yield resource("ConfigMap", NAME + "-config", data={
        "mediamtx.yml": (ROOT / "services/streaming/media-adapter/mediamtx.yml").read_text(),
        "init-origin.py": INIT,
    })
    yield resource("ConfigMap", NAME + "-streaming", data={
        "STREAMING_MEDIA_ORIGINS": json.dumps(inventory, separators=(",", ":")),
        "STREAMING_MAX_LIVE_SESSIONS": str(args.platform_limit),
        "STREAMING_RTMP_INGEST_BASE_URL": f"rtmps://{args.ingest_domain}:1936/live",
    })
    yield resource("Service", NAME, {
        "clusterIP": "None", "selector": SELECTOR,
        "ports": [port("control", 9997), port("hls", 8888)],
    })
    yield resource("Service", INGEST, {
        "type": "LoadBalancer",
        "selector": {"app.kubernetes.io/name": INGEST},
        "ports": [port("rtmps", 1936)],
    })

    origin_env = [
        env("MEDIA_NATIVE_RECORDING", "true"),
        env("MTX_PATHDEFAULTS_RECORD", "true"),
        env("MTX_PATHDEFAULTS_RECORDFORMAT", "mpegts"),
        env("MTX_PATHDEFAULTS_RECORDPARTDURATION", "200ms"),
        env("MTX_PATHDEFAULTS_RECORDSEGMENTDURATION", "2s"),
        env("MTX_PATHDEFAULTS_RECORDDELETEAFTER", "0s"),
        secret_env("MTX_AUTHHTTPFINGERPRINT", "media-origin-settings", "STREAMING_CERT_FINGERPRINT"),
        secret_env("MTX_HLSCDNSECRET", "media-origin-settings", "MEDIA_HLS_SECRET"),
        env("MTX_APIENCRYPTION", "true"),
        env("MTX_HLSENCRYPTION", "true"),
        env("MTX_RTMPENCRYPTION", "strict"),
        env("MTX_HLSVARIANT", "fmp4"),
        env("MTX_APISERVERCERT", "/run/internal/tls.crt"),
        env("MTX_APISERVERKEY", "/run/internal/tls.key"),
        env("MTX_HLSSERVERCERT", "/run/internal/tls.crt"),
        env("MTX_HLSSERVERKEY", "/run/internal/tls.key"),
        env("MTX_RTMPSERVERCERT", "/run/public/tls.crt"),
        env("MTX_RTMPSERVERKEY", "/run/public/tls.key"),
    ]
    yield resource("StatefulSet", NAME, {
        "serviceName": NAME, "selector": {"matchLabels": SELECTOR},
        "updateStrategy": {"type": "OnDelete"},
        "template": {
            "metadata": {"labels": SELECTOR},
            "spec": {
                "automountServiceAccountToken": False,
                "terminationGracePeriodSeconds": 60,
                "securityContext": pod_security(),
                "topologySpreadConstraints": [{
                    "maxSkew": 1, "topologyKey": "kubernetes.io/hostname",
                    "whenUnsatisfiable": "ScheduleAnyway", "labelSelector": {"matchLabels": SELECTOR},
                }],
                "initContainers": [pod_container("origin-auth", args.python_image, [
                    {"name": "POD_NAME", "valueFrom": {"fieldRef": {"fieldPath": "metadata.name"}}},
                    secret_env("MEDIA_AUTH_TOKEN", "media-origin-settings"),
                    env("MEDIA_AUTH_ENDPOINT", args.auth_url),
                ], [mount("configuration", "/etc/media"), mount("origin-auth", "/run/origin", False)],
                    command=["python", "/etc/media/init-origin.py"])],
                "containers": [pod_container(NAME, args.media_image, origin_env, [
                    mount("configuration", "/etc/media"), mount("origin-auth", "/run/origin"),
                    mount("internal-tls", "/run/internal"), mount("public-tls", "/run/public"),
                    mount("recordings", "/data/native", False),
                ],
                    command=["/bin/sh", "-ec"],
                    args=['export MTX_AUTHHTTPADDRESS="$(cat /run/origin/auth-url)"; exec /mediamtx /etc/media/mediamtx.yml'],
                    ports=[{"name": name, "containerPort": n} for name, n in
                           [("rtmps", 1936), ("hls", 8888), ("control", 9997)]],
                    readinessProbe={"tcpSocket": {"port": "rtmps"}, "periodSeconds": 3},
                    resources={"requests": {"cpu": args.cpu, "memory": args.memory}},
                )],
                "volumes": [
                    volume("configuration", "configMap", name=NAME + "-config"),
                    volume("origin-auth", "emptyDir", medium="Memory"),
                    volume("internal-tls", "secret", secretName="media-origin-internal-tls"),
                    volume("public-tls", "secret", secretName="media-origin-public-tls"),
                    volume("recordings", "persistentVolumeClaim", claimName=args.recordings_claim),
                ],
            },
        },
    }, version="apps/v1")
    yield resource("ServiceAccount", SCALER)
    yield resource("Role", SCALER, version="rbac.authorization.k8s.io/v1", rules=[
        {"apiGroups": ["apps"], "resources": ["statefulsets"],
         "resourceNames": [NAME], "verbs": ["get"]},
        {"apiGroups": ["apps"], "resources": ["statefulsets/scale"],
         "resourceNames": [NAME], "verbs": ["get", "patch"]},
    ])
    yield resource("RoleBinding", SCALER, version="rbac.authorization.k8s.io/v1",
                   subjects=[{"kind": "ServiceAccount", "name": SCALER}],
                   roleRef={"apiGroup": "rbac.authorization.k8s.io", "kind": "Role", "name": SCALER})
    router_config = haproxy_config(ids, private, args.capacity)
    scaler_code = (HERE / "scaler.py").read_text()
    yield resource("ConfigMap", INGEST, data={"scaler.py": scaler_code, "haproxy.cfg": router_config})
    labels = {"app.kubernetes.io/name": INGEST}
    yield resource("Deployment", INGEST, {
        "replicas": 1,
        "strategy": {"type": "Recreate"},
        "selector": {"matchLabels": labels},
        "template": {
            "metadata": {"labels": labels, "annotations": {
                "streaming/config-sha256": hashlib.sha256((router_config + scaler_code).encode()).hexdigest(),
            }},
            "spec": {
                "serviceAccountName": SCALER, "automountServiceAccountToken": False,
                "securityContext": pod_security(),
                "containers": [
                    pod_container("haproxy", args.haproxy_image, [], [
                        mount("configuration", "/etc/ingest"), mount("router", "/run/router", False),
                    ], command=["haproxy", "-W", "-db", "-f", "/etc/ingest/haproxy.cfg"],
                        ports=[{"name": "rtmps", "containerPort": 1936},
                               {"name": "health", "containerPort": 1937}],
                        readinessProbe={"httpGet": {"port": "health", "path": "/readyz"},
                                        "periodSeconds": 3},
                        resources={"requests": {"cpu": "100m", "memory": "64Mi"}}),
                    pod_container(SCALER, args.python_image, [
                        env("ORIGIN_STATEFULSET", NAME), env("ORIGIN_MIN_REPLICAS", args.minimum),
                        env("ORIGIN_MAX_REPLICAS", args.maximum), env("ORIGIN_SPARE_SLOTS", args.spare),
                        env("ORIGIN_IDLE_SECONDS", args.idle_seconds),
                        env("STREAMING_OPERATOR_URL", args.operator_url),
                        env("STREAMING_CA_FILE", "/run/operator/ca.crt"),
                        env("STREAMING_OPERATOR_TOKEN_FILE", "/run/operator/token"),
                        env("HAPROXY_SOCKET", "/run/router/admin.sock"),
                    ], [
                        mount("configuration", "/etc/ingest"), mount("operator", "/run/operator"),
                        mount("router", "/run/router"),
                        mount("kubernetes", "/var/run/secrets/kubernetes.io/serviceaccount"),
                    ], command=["python", "-u", "/etc/ingest/scaler.py"],
                        resources={"requests": {"cpu": "50m", "memory": "64Mi"}}),
                ],
                "volumes": [
                    volume("configuration", "configMap", name=INGEST),
                    volume("router", "emptyDir", medium="Memory"),
                    volume("operator", "secret", secretName="media-origin-operator"),
                    volume("kubernetes", "projected", sources=[
                        {"serviceAccountToken": {"path": "token", "expirationSeconds": 3600}},
                        {"configMap": {"name": "kube-root-ca.crt", "items": [{"key": "ca.crt", "path": "ca.crt"}]}},
                        {"downwardAPI": {"items": [{"path": "namespace", "fieldRef": {
                            "apiVersion": "v1", "fieldPath": "metadata.namespace",
                        }}]}},
                    ]),
                ],
            },
        },
    }, version="apps/v1")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--media-image", required=True)
    parser.add_argument("--ingest-domain", required=True)
    parser.add_argument("--recordings-claim", required=True)
    parser.add_argument("--platform-limit", required=True, type=int)
    parser.add_argument("--maximum", default=3, type=int)
    parser.add_argument("--minimum", default=1, type=int)
    parser.add_argument("--capacity", default=5, type=int)
    parser.add_argument("--spare", default=1, type=int)
    parser.add_argument("--idle-seconds", default=180, type=int)
    parser.add_argument("--operator-url", default="https://live:8091")
    parser.add_argument("--auth-url", default="https://live:8090/internal/media/auth")
    parser.add_argument("--cluster-domain", default="cluster.local")
    parser.add_argument("--python-image", default="python:3.13-alpine")
    parser.add_argument("--haproxy-image", default="haproxy:3.2-alpine")
    parser.add_argument("--cpu", default="1")
    parser.add_argument("--memory", default="512Mi")
    args = parser.parse_args()
    if not (1 <= args.minimum <= args.maximum <= 32 and 1 <= args.capacity <= 100
            and 1 <= args.platform_limit <= 100 and args.spare >= 0 and args.idle_seconds >= 30):
        parser.error("invalid replica, capacity, headroom or cooldown limits")
    for host in [args.namespace, args.ingest_domain, args.cluster_domain, args.recordings_claim]:
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host) or ".." in host:
            parser.error(f"invalid DNS name: {host}")
    for value in [args.auth_url, args.operator_url]:
        url = urlsplit(value)
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
            parser.error("the Streaming private URLs must use HTTPS without credentials")
    for item in resources(args):
        item["metadata"]["namespace"] = args.namespace
        print("---")
        print(json.dumps(item, indent=2))


if __name__ == "__main__":
    main()
