#!/usr/bin/env python3
"""Full live HLS transport curve, separate from the decoded Firefox curve."""
import json
import time
import uuid

from curves import setup
from run import GEN, ROOT, WORK, Nodes, k6, prepare, save, utc


def measure(n,context,root,viewers,repeat,seconds=120,start_at_ms=None,cooldown=15):
    token='hls-'+uuid.uuid4().hex[:12]
    time.sleep(cooldown)
    env=dict(P4_FIXTURE=WORK+'/fixture.json',P4_ORIGIN=context['origin'],P4_SECONDS=str(seconds),P4_LOAD=str(viewers),
             START_AT_MS=str(start_at_ms or int((time.time()+3)*1000)),K6_LOCAL_IPS=','.join(context['client_addresses']))
    print(utc(),'HLS transport viewers',viewers,'repeat',repeat,flush=True)
    m=k6(n,root/token,'hls.js',env)['metrics']
    row=dict(m,id=token,viewers=viewers,repeat=repeat,sha=context['sha'],finished_utc=utc(),
             mbps=m['bytes']*8/1e6/seconds,error_pct=100*m['errors']/max(1,m['requests']),
             requests_per_minute=m['requests']/seconds*60,
             first_segment_p95_ms=m['first_segment'].get('p(95)'),client_ip_count=len(context['client_addresses']))
    row['accepted']=(m['leases']==viewers and m['segments']>=viewers and not m['errors'] and not m['stalls'] and not m['lease_errors'])
    row['generator_host_busy_percent']=m.get('generator_active_busy_percent',m.get('generator_host_busy_percent'))
    save(root/token/'row.json',row)
    print('HLS result',viewers,'Mbps',round(row['mbps'],1),'errors',m['errors'],'stalls',m['stalls'],
          'generator busy%',m.get('generator_host_busy_percent'),flush=True)
    return row


def run(n,context,root):
    context=setup(n,context)
    n.ssh(GEN,f'cat > {WORK}/hls.js',stdin=(ROOT/'labs/p4-cloud/hls.js').read_text())
    root.mkdir(parents=True,exist_ok=True);rows=[json.loads(p.read_text()) for p in root.glob('*/row.json')]
    failures=0
    for viewers in (1,5,10,25,50,100,200,400):
        matching=[r for r in rows if r['viewers']==viewers and r['repeat']==1]
        row=matching[0] if matching else measure(n,context,root,viewers,1)
        if not matching:rows.append(row)
        save(root/'runs.json',rows)
        failures=failures+1 if not row['accepted'] else 0
        if failures>=2 and len(rows)>=5:break
    bad=sorted(r['viewers'] for r in rows if not r['accepted'])
    good=sorted(r['viewers'] for r in rows if r['accepted'] and (not bad or r['viewers']<bad[0]))
    if bad and good:
        for viewers in sorted(set([good[-1],(good[-1]+bad[0])//2,bad[0]])):
            if not any(r['viewers']==viewers and r['repeat']==2 for r in rows):
                rows.append(measure(n,context,root,viewers,2));save(root/'runs.json',rows)
    save(root/'knee.json',dict(last_accepted_before_failure=good[-1] if good else None,
        first_rejected=bad[0] if bad else None,tested_max=max(r['viewers'] for r in rows),
        interpretation='Actual HLS transfer + leases; transport limit, not proof of decoded playback capacity.'))


if __name__=='__main__':
    n=Nodes(str(ROOT/'infra/cloud/.state/operator'),str(ROOT/'infra/cloud/.state/known_hosts'))
    run(n,prepare(n),ROOT/'test-results/p4-cloud/hls')
