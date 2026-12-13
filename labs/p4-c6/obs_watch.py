#!/usr/bin/env python3
"""Time an OBS broadcast end to end: OBS -> RTMPS -> MediaMTX -> HLS -> viewer (STREAMING-41).

Run from the checkout in Linux or WSL with the stack up. Prepare the stream in the web app first
(/studio, "Credenciales de emisión"), copy "Servidor" and "Clave de retransmisión" into OBS, and pass
the stream id or the viewer's /watch/<streamId> address:

    python3 labs/p4-c6/obs_watch.py <streamId | https://.../watch/<streamId>> [--rounds 2]

For each round the operator presses Enter when clicking "Iniciar transmisión" in OBS. Through the
public edge, as an anonymous viewer, the script records when the watch screen announces a playable
session, when the master playlist answers, and when the first media segment downloads. The operator
presses Enter again on seeing the image in the other browser session, and once more after stopping
OBS; the script then waits for the stream to leave the playable state. The session id of every
round correlates the broadcast with the Live/Media logs. Only ids, times and statuses are saved.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

ROOT = Path(__file__).resolve().parents[2]
STATE = Path(os.environ.get("STREAMING_STATE", ROOT / "infra/p1/.state-local")).expanduser()
OUT = ROOT / "test-results" / "p4-c6"


def iso(stamp):
    return None if stamp is None else datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="milliseconds")


def ms(later, earlier):
    return None if later is None or earlier is None else round((later - earlier) * 1000)


class Viewer:
    def __init__(self):
        env = dict(line.split("=", 1) for line in (STATE / "environment.env").read_text().splitlines() if "=" in line)
        self.origin = env["WEB_ORIGIN"]
        tls = ssl.create_default_context(cafile=str(STATE / "ca.crt"))
        tls.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
        self.http = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=tls))

    def get(self, path):
        request = urllib.request.Request(self.origin + path, headers={"Accept": "*/*", "X-Request-ID": "obs_" + uuid.uuid4().hex[:24]})
        try:
            with self.http.open(request, timeout=10) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()
        except OSError:
            return 0, {}, b""

    def watch(self, stream_id):
        status, _, body = self.get("/api/screens/watch/" + urllib.parse.quote(stream_id))
        try:
            return status, json.loads(body)
        except ValueError:
            return status, {}


def first_segment(viewer, master):
    """Path of the first media segment the playlists announce, or None while not ready."""
    status, _, playlist = viewer.get(master)
    if status != 200:
        return None
    variant = next((l for l in playlist.decode(errors="replace").splitlines() if l and not l.startswith("#")), None)
    if not variant:
        return None
    variant_path = urllib.parse.urljoin(master, variant)
    status, _, media = viewer.get(variant_path)
    segment = next((l for l in media.decode(errors="replace").splitlines() if l and not l.startswith("#")), None) if status == 200 else None
    return urllib.parse.urljoin(variant_path, segment) if segment else None


def wait_enter(prompt, mark, key):
    input(prompt)
    mark[key] = time.time()


def round_trip(viewer, stream_id, number):
    marks = {}
    print(f"\n== Ronda {number}")
    wait_enter("1) Presiona Enter en el momento en que oprimes 'Iniciar transmisión' en OBS... ", marks, "obsStart")
    seen = threading.Thread(target=wait_enter, args=("2) Cuando VEAS la imagen en la otra sesión del navegador, presiona Enter. ", marks, "seen"))
    seen.start()
    session_id = None
    deadline = time.time() + 180
    while time.time() < deadline and not marks.get("firstSegment"):
        status, screen = viewer.watch(stream_id)
        playable = status == 200 and (screen.get("stream") or {}).get("availability") == "PLAYABLE"
        if playable and "playable" not in marks:
            marks["playable"] = time.time()
            session_id = (screen.get("session") or {}).get("sessionId")
            print(f"   sesión reproducible: {session_id}")
        renditions = screen.get("renditions") or {}
        if renditions.get("status") == "AVAILABLE" and "renditions" not in marks:
            marks["renditions"] = time.time()
        if "renditions" in marks:
            segment = first_segment(viewer, renditions["data"]["masterPlaylistUri"])
            if segment:
                status, head, part = viewer.get(segment)
                if status == 200 and part:
                    marks["firstSegment"] = time.time()
                    print(f"   primer segmento descargado: {len(part)} B ({head.get('Content-Type')})")
        time.sleep(0.25)
    seen.join()
    marks["obsStop"] = None
    input("3) Ahora detén la transmisión en OBS y presiona Enter en ese momento... ")
    marks["obsStop"] = time.time()
    deadline = time.time() + 120
    while time.time() < deadline:
        status, screen = viewer.watch(stream_id)
        if status == 200 and (screen.get("stream") or {}).get("availability") != "PLAYABLE":
            marks["ended"] = time.time()
            break
        time.sleep(0.5)
    result = {"round": number, "streamId": stream_id, "sessionId": session_id,
              "marks": {k: iso(v) for k, v in marks.items()},
              "msToPlayable": ms(marks.get("playable"), marks["obsStart"]),
              "msToFirstSegment": ms(marks.get("firstSegment"), marks["obsStart"]),
              "msToSeenByOperator": ms(marks.get("seen"), marks["obsStart"]),
              "msStopToNotPlayable": ms(marks.get("ended"), marks["obsStop"])}
    print("   " + json.dumps({k: v for k, v in result.items() if k.startswith("ms")}))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("stream_id")
    parser.add_argument("--rounds", type=int, default=2)
    args = parser.parse_args()
    args.stream_id = urllib.parse.urlsplit(args.stream_id).path.rstrip("/").rsplit("/", 1)[-1]
    viewer = Viewer()
    status, screen = viewer.watch(args.stream_id)
    if status != 200:
        raise SystemExit(f"La pantalla watch respondió {status}: revisa el streamId y que el stack esté arriba")
    print(f"Emisión {args.stream_id}: {(screen.get('stream') or {}).get('title')!r} en {viewer.origin}")
    rounds = [round_trip(viewer, args.stream_id, n + 1) for n in range(args.rounds)]
    folder = OUT / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-obs")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "obs.json").write_text(json.dumps({"origin": viewer.origin, "rounds": rounds}, indent=2, ensure_ascii=False) + "\n",
                                     encoding="utf-8")
    print("Guardado en", folder)


if __name__ == "__main__":
    main()
