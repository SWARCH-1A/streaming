#!/usr/bin/env python3
"""Verify stop/start of the existing eight-node installation after measurements finish."""
import argparse
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from client import Client
from fixture import PRIVATE
from media import hls_assets
from run import ROOT,Nodes,save,utc
from deploy import load


def fingerprint(value):return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wait',action='store_true')
    args=parser.parse_args();out=ROOT/'test-results/p4-cloud'
    if args.wait:
        while not (out/'fast-complete.json').exists():time.sleep(3)
    fixture=json.loads(PRIVATE.read_text())
    before=Client(fixture['baseUrl'])
    catalog=before.call('/api/taxonomy')
    vod=before.call('/api/vods/'+fixture['vod']['vodId'])
    timeline=before.call('/api/vods/'+fixture['vod']['vodId']+'/timeline')
    n=Nodes(str(ROOT/'infra/cloud/.state/operator'),str(ROOT/'infra/cloud/.state/known_hosts'))
    # Seed/verify host trust by EC2 identity before public addresses are released.
    n.each(lambda node:n.ssh(node,'true',label='pre-restart host identity'))
    entries={name:n.inventory[name]['public_ip'] for name in ('edge','media')}
    started=utc();t0=time.monotonic()
    subprocess.run([sys.executable,str(ROOT/'infra/cloud/power.py'),'stop'],check=True)
    deadline=time.monotonic()+240
    while True:
        _,inventory,_=load(allow_down=True)
        if all(v['state']=='stopped' for v in inventory.values()):break
        if time.monotonic()>deadline:raise RuntimeError('Stop did not complete within four minutes')
        time.sleep(5)
    stopped=utc()
    subprocess.run([sys.executable,str(ROOT/'infra/cloud/power.py'),'start'],check=True,timeout=600)
    after=Client(fixture['baseUrl'])
    assert fingerprint(after.call('/api/taxonomy'))==fingerprint(catalog)
    assert fingerprint(after.call('/api/vods/'+fixture['vod']['vodId']))==fingerprint(vod)
    assert fingerprint(after.call('/api/vods/'+fixture['vod']['vodId']+'/timeline'))==fingerprint(timeline)
    account=fixture['accounts'][0]
    identity=after.call('/api/identity/sessions','POST',dict(login=account['handle'],password=fixture['password']))
    assert identity['userId']==account['userId']
    assets=hls_assets(fixture['baseUrl'],fixture['vod']['playbackPath'])
    refreshed=Nodes(str(ROOT/'infra/cloud/.state/operator'),str(ROOT/'infra/cloud/.state/known_hosts'))
    assert all(refreshed.inventory[name]['public_ip']==ip for name,ip in entries.items())
    mobile=Client('https://'+entries['edge']+':3446')
    assert fingerprint(mobile.call('/api/taxonomy'))==fingerprint(catalog)
    result=dict(started_utc=started,stopped_utc=stopped,finished_utc=utc(),elapsed_s=time.monotonic()-t0,
        nodes=len(refreshed.inventory),login_preserved=True,catalog_preserved=True,vod_metadata_preserved=True,
        timeline_preserved=True,vod_assets_readable=True,vod_asset_sizes=[v['bytes'] for v in assets],
        entry_ips_preserved=True,web_tls_verified=True,mobile_tls_verified=True,state='running',
        automatic_stop='six hours after start readiness; use power.py stop to stop earlier')
    save(out/'recovery.json',result)
    print('Verified eight-node stop/start, persisted login/catalog/VOD/timeline, trusted web/mobile TLS',flush=True)


if __name__=='__main__':main()
