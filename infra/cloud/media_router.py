"""Reconcile the static RTMPS pool with Live's authoritative health/drain flags."""
import json
import os
import socket
import ssl
import time
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener

IDS = {"media-origin-0", "media-origin-1"}


def reconcile(origins, control):
    by_id = {origin["id"]: origin for origin in origins}
    if set(by_id) != IDS:
        raise ValueError("Live and HAProxy origin inventories differ")
    for node in sorted(IDS):
        origin = by_id[node]
        state = "ready" if origin["ready"] and origin["accepting"] else "drain"
        control(node, state)


def control(node, state):
    with socket.create_connection(("127.0.0.1", 19999), timeout=2) as connection:
        connection.sendall(f"set server origins/{node} state {state}\n".encode())
        connection.shutdown(socket.SHUT_WR)
        if connection.recv(1024).strip():
            raise RuntimeError("HAProxy rejected origin state")


def main():
    context = ssl.create_default_context(cafile="/run/secrets/ca.crt")
    opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context))
    previous = None
    while True:
        try:
            request = Request("https://live:8091/internal/streaming/media-origins", headers={
                "Authorization": "Bearer " + os.environ["MEDIA_ORIGIN_OPERATOR_TOKEN"]})
            with opener.open(request, timeout=3) as response:
                origins = json.load(response)["origins"]
            reconcile(origins, control)
            status = tuple((x["id"], x["ready"], x["accepting"]) for x in origins)
        except Exception:
            # Preserve established sessions; stop assigning new connections while health is unknown.
            for node in sorted(IDS):
                try:
                    control(node, "drain")
                except OSError:
                    pass
            status = "unavailable"
        if status != previous:
            print(json.dumps({"event": "media_pool_state", "state": status}), flush=True)
            previous = status
        time.sleep(2)


if __name__ == "__main__":
    main()
