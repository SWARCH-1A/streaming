#!/usr/bin/env python3
"""Deadline profile: five SSR levels, five integrated Chat/Media levels and nominal checks."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
import time

import browser_curve
import chat_curve
import curves
import hls_curve
import media
import nominal
from run import GEN, ROOT, WORK, Nodes, prepare, save, utc


def bracket(rows,key):
    bad=sorted(r[key] for r in rows if not r['accepted'])
    good=sorted(r[key] for r in rows if r['accepted'] and (not bad or r[key]<bad[0]))
    return dict(last_accepted_before_failure=good[-1] if good else None,first_rejected=bad[0] if bad else None,
                interpretation='Observed validity/SLO threshold in the stated load profile; not automatic proof of CPU saturation')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--until',required=True,help='UTC ISO deadline for measurements; reserve recovery/documentation separately')
    a=p.parse_args();deadline=datetime.fromisoformat(a.until).timestamp()
    root=ROOT/'test-results/p4-cloud'
    while not (root/'media-vod-decoded.json').exists():
        if time.time()>deadline-1800:raise RuntimeError('Media acceptance not complete; inspect media-smoke.log')
        time.sleep(3)
    n=Nodes(str(ROOT/'infra/cloud/.state/operator'),str(ROOT/'infra/cloud/.state/known_hosts'))
    media.ensure_sources(n)
    context=curves.setup(n,prepare(n))
    n.each(lambda node:n.ssh(node,'sudo shutdown -c 2>/dev/null || true; sudo shutdown -h +360',label='session stop safeguard'))
    save(root/'deadline-profile.json',dict(started_utc=utc(),deadline=a.until,seconds_per_point=120,
          scope='A1 retained; eight A2 paired points; five SSR levels; five integrated Chat/Media levels; decoded baseline; nominal if time remains',
          omitted=['extra A2 repetitions','isolated login/taxonomy/VOD-segment curves','RTMPS capacity sweep','100 decoded Firefox players'],
          note='Chat and Media curves share a paired integrated load; do not interpret them as isolated component capacities'))
    try:
        folder=root/'curves/ssr-channel';folder.mkdir(parents=True,exist_ok=True)
        spec=curves.FLOWS['ssr-channel'];spec['cooldown']=10
        rows=[json.loads(path.read_text()) for path in folder.glob('*/row.json')]
        for level in (1,25,100,300,600):
            if any(r['offered']==level for r in rows):continue
            if time.time()>deadline-1500:break
            rows.append(curves.measure(n,context,root/'curves','ssr-channel',level,1,120))
            curves.report(folder,spec)
        chat_curve.prepare_chat(n)
        n.ssh(GEN,f'cat > {WORK}/hls.js',stdin=(ROOT/'labs/p4-cloud/hls.js').read_text())
        chat_root,hls_root=root/'chat',root/'hls'
        chat_rows=[json.loads(path.read_text()) for path in chat_root.glob('*/row.json')]
        hls_rows=[json.loads(path.read_text()) for path in hls_root.glob('*/row.json')]
        for stage,(readers,viewers) in enumerate(((5,1),(25,5),(100,15),(300,50),(600,100)),1):
            if any(r.get('integrated_stage')==stage for r in chat_rows) and any(r.get('integrated_stage')==stage for r in hls_rows):continue
            if time.time()>deadline-300:break
            start=int((time.time()+max(15,int(readers*.04)+15))*1000)
            print(utc(),'integrated stage',stage,'chat readers',readers,'HLS viewers',viewers,flush=True)
            with ThreadPoolExecutor(2) as pool:
                chat=pool.submit(chat_curve.measure,n,context,chat_root,readers,1,120,5,start)
                hls=pool.submit(hls_curve.measure,n,context,hls_root,viewers,1,120,start,5)
                results=(chat.result(),hls.result())
            for row,folder,all_rows in ((results[0],chat_root,chat_rows),(results[1],hls_root,hls_rows)):
                row.update(integrated_stage=stage,concurrent_chat_readers=readers,concurrent_hls_viewers=viewers,
                           load_profile='integrated-chat-media',measured_start_epoch_ms=start,seconds=120)
                save(folder/row['id']/'row.json',row);all_rows.append(row);save(folder/'runs.json',all_rows)
            save(chat_root/'knee.json',bracket(chat_rows,'readers'));save(hls_root/'knee.json',bracket(hls_rows,'viewers'))
        # The image was built during preparation, not during any measured point.
        if time.time()<deadline-850:
            browser_root=root/'browser';row=browser_curve.measure(n,context,browser_root,1,1,120)
            row['scope']='decoded baseline, not a playback-capacity curve'
            save(browser_root/row['id']/'row.json',row);save(browser_root/'runs.json',[row])
        if time.time()<deadline-720:
            nominal.run(n,context,root/'nominal')
        else:
            save(root/'nominal-omitted.json',dict(reason='user deadline; continuous ten-minute nominal run not started',utc=utc()))
    finally:
        n.ssh(GEN,f'touch {WORK}/publishers/stop',label='stop owned test publishers')
    save(root/'fast-complete.json',dict(finished_utc=utc(),sha=context['sha']))


if __name__=='__main__':main()
