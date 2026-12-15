#!/usr/bin/env python3
"""Continue after the controlled A2 series; every completed curve point is resumable."""
import argparse
import fcntl
import json
from pathlib import Path
import time

import browser_curve
import cache_checks
import chat_curve
import clients
import curves
from fixture import PRIVATE
import hls_curve
import media
import nominal
import rtmps_curve
from run import ROOT, Nodes, prepare, save, utc

OUT=ROOT/'test-results/p4-cloud'


def arm(n):
    n.each(lambda node:n.ssh(node,'sudo shutdown -c 2>/dev/null || true; sudo shutdown -h +360',label='six-hour campaign safeguard'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wait-a2',action='store_true')
    args=parser.parse_args()
    if args.wait_a2:
        until=time.monotonic()+10800
        while not (OUT/'a2-complete.json').exists():
            if time.monotonic()>until:raise RuntimeError('A2 did not complete; no later load was started')
            time.sleep(15)
    if not (OUT/'a2-complete.json').exists():
        raise RuntimeError('Finish the A2 controlled series before creating fixtures or applying stress')
    n=Nodes(str(ROOT/'infra/cloud/.state/operator'),str(ROOT/'infra/cloud/.state/known_hosts'))
    context=prepare(n);arm(n)
    phases={
        'cache-checks':lambda:cache_checks.run(n,context,OUT/'cache-checks'),
        'media-pool':lambda:media.wait_vod(json.loads(PRIVATE.read_text()),OUT,n=n)
                      if (OUT/'media-pool.json').exists() else media.smoke(n,OUT),
        'rtmps':lambda:rtmps_curve.run(n,context,OUT/'rtmps'),
        'curves':lambda:curves.run(n,context,OUT/'curves',
                   ['edge-static','ssr-channel','gateway-channel','taxonomy','login','vod-segment']),
        'chat':lambda:chat_curve.run(n,context,OUT/'chat'),
        'hls':lambda:hls_curve.run(n,context,OUT/'hls'),
        'browser':lambda:browser_curve.run(n,context,OUT/'browser'),
        'nominal':lambda:nominal.run(n,context,OUT/'nominal'),
    }
    clients.configure(n)
    try:
        for name,execute in phases.items():
            marker=OUT/(name+'-complete.json')
            if marker.exists():continue
            print(utc(),'phase',name,flush=True)
            arm(n)
            if name in ('rtmps','curves','chat','hls','browser','nominal'):
                media.ensure_sources(n)
            execute()
            save(marker,dict(finished_utc=utc(),sha=context['sha']))
    finally:
        # FFmpeg children are owned by their detached driver; stop through its
        # control file, never through a broad process kill on shared machines.
        n.ssh('load-http','touch /opt/vault/perf/publishers/stop',label='stop owned synthetic publishers')
    save(OUT/'campaign-complete.json',dict(finished_utc=utc(),sha=context['sha']))
    print(utc(),'campaign measurements saved; perform power recovery rehearsal before stopping the environment',flush=True)


if __name__=='__main__':
    with (ROOT/'infra/cloud/.state/campaign.lock').open('w') as guard:
        try:fcntl.flock(guard,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise SystemExit('A cloud performance campaign is already running')
        main()
