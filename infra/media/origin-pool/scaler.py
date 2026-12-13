"""Scale one MediaMTX StatefulSet using Streaming's authoritative admission counts."""

import json
import os
from pathlib import Path
import socket
import ssl
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

SERVICE_ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")
ORIGINS_PATH = "/internal/streaming/media-origins"


class Api:
    def __init__(self, base_url, ca, bearer):
        self.base_url = base_url.rstrip("/")
        self.context = ssl.create_default_context(cafile=ca)
        self.bearer = bearer

    def call(self, path, method="GET", body=None):
        request = Request(
            self.base_url + path,
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={
                "Authorization": "Bearer " + self.bearer(),
                "Accept": "application/json",
                "Content-Type": "application/merge-patch+json" if method == "PATCH" else "application/json",
            },
        )
        with urlopen(request, timeout=8, context=self.context) as response:
            return json.load(response) if response.status != 204 else None


class Router:
    """Apply the Live drain flags without interrupting established TCP sessions."""

    def __init__(self, address, slots):
        self.address = address
        self.slots = slots

    def sync(self, origins):
        for id in self.slots:
            node = origins[id]
            state = "ready" if node["ready"] and node["accepting"] else "drain"
            with socket.socket(socket.AF_UNIX) as connection:
                connection.settimeout(2)
                connection.connect(self.address)
                connection.sendall(f"set server origins/{id} state {state}\n".encode())
                connection.shutdown(socket.SHUT_WR)
                if connection.recv(1024).strip():
                    raise ValueError("HAProxy rejected the origin state")


class Scaler:
    def __init__(self, kube, streaming, statefulset, slots, minimum, spare, idle_seconds, router=None):
        self.kube = kube
        self.streaming = streaming
        self.statefulset = statefulset
        self.slots = slots
        self.minimum = minimum
        self.spare = spare
        self.idle_seconds = idle_seconds
        self.router = router
        self.candidate = None
        self.idle_since = None
        self.drained_since = None

    def reset(self):
        self.candidate = None
        self.idle_since = None
        self.drained_since = None

    def accepting(self, id, enabled):
        self.streaming.call(ORIGINS_PATH + "/" + quote(id, safe=""), "PUT", {"accepting": enabled})

    def resize(self, current, replicas):
        self.kube.call(self.statefulset + "/scale", "PATCH", {
            "metadata": {"resourceVersion": current["metadata"]["resourceVersion"]},
            "spec": {"replicas": replicas},
        })
        print(f"MediaMTX replicas {current['spec']['replicas']} -> {replicas}", flush=True)
        self.reset()

    def step(self, now):
        live = self.streaming.call(ORIGINS_PATH)
        by_id = {origin["id"]: origin for origin in live["origins"]}
        if set(by_id) != set(self.slots):
            raise ValueError("HAProxy and Streaming must have the same origin inventory")
        if self.router:
            self.router.sync(by_id)
        status = self.kube.call(self.statefulset)
        scale = self.kube.call(self.statefulset + "/scale")
        replicas = scale["spec"]["replicas"]
        if not 0 <= replicas <= len(self.slots):
            raise ValueError("StatefulSet replica count exceeds the origin inventory")
        running = [by_id[id] for id in self.slots[:replicas]]
        ready = [node for node in running if node["ready"]]
        used = sum(node["active"] for node in by_id.values())
        if replicas < self.minimum:
            self.accepting(self.slots[replicas], True)
            self.resize(scale, replicas + 1)
            return

        # Reconcile only one scale operation at a time. The private API determines
        # usable capacity and Kubernetes confirms the previous resize has settled.
        settled = (
            status.get("status", {}).get("readyReplicas", 0) == replicas
            and scale["status"]["replicas"] == replicas
            and len(ready) == replicas
        )
        free = sum(max(0, node["capacity"] - node["active"]) for node in ready if node["accepting"])
        tail = running[-1]
        if free <= self.spare and used < live["maxSessions"]:
            if not tail["accepting"] and tail["ready"]:
                self.accepting(tail["id"], True)
                self.reset()
                return
            if replicas < len(self.slots) and settled:
                self.accepting(self.slots[replicas], True)
                self.resize(scale, replicas + 1)
                return
        if not settled or replicas == self.minimum:
            self.reset()
            return

        # Downscale only the highest ordinal. The remaining origins must keep headroom
        # even after the tail's current sessions and reservations have ended.
        capacity_without_tail = sum(node["capacity"] for node in ready[:-1] if node["accepting"])
        can_shrink = capacity_without_tail - used > self.spare
        if not can_shrink:
            if not tail["accepting"]:
                self.accepting(tail["id"], True)
            self.reset()
            return

        if self.candidate != tail["id"]:
            self.reset()
            self.candidate = tail["id"]
            self.idle_since = now
        if tail["accepting"]:
            if now - self.idle_since >= self.idle_seconds:
                self.accepting(tail["id"], False)
                print(f"Draining {tail['id']}", flush=True)
            return
        if tail["active"] != 0:
            self.drained_since = None
            return
        if self.drained_since is None:
            self.drained_since = now
        if now - self.drained_since >= 30:
            self.resize(scale, replicas - 1)


def main():
    namespace = (SERVICE_ACCOUNT / "namespace").read_text().strip()
    name = os.environ["ORIGIN_STATEFULSET"]
    maximum = int(os.environ["ORIGIN_MAX_REPLICAS"])
    minimum = int(os.environ.get("ORIGIN_MIN_REPLICAS", "1"))
    spare = int(os.environ.get("ORIGIN_SPARE_SLOTS", "1"))
    idle = int(os.environ.get("ORIGIN_IDLE_SECONDS", "180"))
    if not 1 <= minimum <= maximum <= 32 or spare < 0 or idle < 30:
        raise ValueError("invalid autoscaler limits")
    kube = Api("https://kubernetes.default.svc", SERVICE_ACCOUNT / "ca.crt",
               lambda: (SERVICE_ACCOUNT / "token").read_text().strip())
    streaming = Api(os.environ["STREAMING_OPERATOR_URL"], os.environ["STREAMING_CA_FILE"],
                    lambda: Path(os.environ["STREAMING_OPERATOR_TOKEN_FILE"]).read_text().strip())
    statefulset = f"/apis/apps/v1/namespaces/{namespace}/statefulsets/{name}"
    slots = [f"{name}-{i}" for i in range(maximum)]
    router = Router(os.environ["HAPROXY_SOCKET"], slots)
    scaler = Scaler(kube, streaming, statefulset, slots, minimum, spare, idle, router)
    while True:
        try:
            scaler.step(time.monotonic())
        except (HTTPError, URLError, OSError, ValueError, KeyError) as error:
            scaler.reset()
            print(f"MediaMTX scaler retrying ({type(error).__name__})", flush=True)
        time.sleep(5)


if __name__ == "__main__":
    main()
