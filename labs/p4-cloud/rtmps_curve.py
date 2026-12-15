#!/usr/bin/env python3
"""Real RTMPS publication curve across the two origins, including the configured cap."""
import json
import time
import uuid

from client import Client
from fixture import PRIVATE, save as save_fixture
import media
from run import GEN, ROOT, WORK, Nodes, Samples, prepare, remote_jobs, save, utc


def provision(n):
    fixture=json.loads(PRIVATE.read_text())
    catalog=Client(fixture['baseUrl']).call('/api/taxonomy')
    for index in range(len(fixture['streams']),13):
        account=fixture['accounts'][index]
        value=Client(fixture['baseUrl'],account['accessToken']).call('/api/channels/'+account['channelId']+'/streams','POST',
            dict(title='Ensayo RTMPS P4 '+str(index),categoryId=catalog['categories'][index%len(catalog['categories'])]['id'],tagIds=[]),
            {'Idempotency-Key':str(uuid.uuid5(uuid.NAMESPACE_URL,fixture['prefix']+'rtmps-'+str(index)))},expected=(201,))
        fixture['streams'].append(dict(value,handle=account['handle'],channelId=account['channelId']))
        save_fixture(fixture)
    fixture['steady_indices']=[i for i in range(6) if i!=fixture['vod_source_index']]
    save_fixture(fixture)
    n.ssh(GEN,f'cat > {WORK}/publishers/streams.json && chmod 600 {WORK}/publishers/streams.json',
          stdin=json.dumps([{'streamId':s['streamId'],'streamKey':s['streamKey']} for s in fixture['streams']]))
    return fixture


def select(n,fixture,number):
    desired=[i for i in range(len(fixture['streams'])) if i!=fixture['vod_source_index']][:number]
    status=json.loads(remote_jobs.read(n,GEN,f'cat {WORK}/publishers/publishers.json'))
    running={int(i) for i,value in status['active'].items() if value}
    actions=([dict(action='stop',index=i) for i in running-set(desired)]
             +[dict(action='start',index=i) for i in desired if i not in running])
    n.ssh(GEN,f'cat > {WORK}/publishers/action.next && mv {WORK}/publishers/action.next {WORK}/publishers/action.json',
          stdin=json.dumps(dict(actions=actions)))
    # Allow all starts, HLS readiness and the ingress queue timeout. This is not
    # part of the two-minute steady-load measurement.
    time.sleep(35+len(actions))
    return desired


def measure(n,context,root,fixture,number,repeat):
    desired=select(n,fixture,number)
    token='rtmps-'+uuid.uuid4().hex[:12];directory=WORK+'/'+token
    streams=[dict(index=i,streamId=fixture['streams'][i]['streamId']) for i in desired]
    print(utc(),'RTMPS sources',number,'repeat',repeat,flush=True)
    code=f"""import json,os,ssl,time,urllib.request
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
p=Path({directory!r});rows=[];streams={streams!r};until=time.monotonic()+120
def read(stream):
 op=urllib.request.build_opener(urllib.request.ProxyHandler({{}}),urllib.request.HTTPSHandler(context=ssl.create_default_context()))
 try:
  with op.open({context['origin']!r}+'/api/streams/'+stream['streamId'],timeout=5) as r:value=json.load(r)
  return {{'index':stream['index'],'availability':value.get('availability'),'sessionId':value.get('sessionId')}}
 except Exception:return {{'index':stream['index'],'availability':'CHECK_FAILED'}}
while time.monotonic()<until:
 status=json.loads(Path({WORK + '/publishers/publishers.json'!r}).read_text())
 with ThreadPoolExecutor(12) as pool:values=list(pool.map(read,streams))
 rows.append({{'epoch':time.time(),'playable':sum(v['availability']=='PLAYABLE' and status['active'].get(str(v['index']),False) for v in values),
  'running_publishers':sum(status['active'].get(str(i['index']),False) for i in streams),'streams':values}})
 time.sleep(5)
result={{'offered_sources':{number},'samples':rows,'duration_s':120}}
(p/'result.next').write_text(json.dumps(result));os.replace(p/'result.next',p/'result.json')
"""
    remote_jobs.start(n,GEN,directory,code)
    with Samples(n,120) as resources:
        result=remote_jobs.result(n,GEN,directory,240)
    origin_state=media.origins(n)
    observed=[r['playable'] for r in result['samples']]
    row=dict(id=token,sources=number,repeat=repeat,seconds=120,min_playable=min(observed),
             max_playable=max(observed),accepted=min(observed)==number,
             active_by_origin={v['id']:v['active'] for v in origin_state['origins']},sha=context['sha'],finished_utc=utc(),
             interpretation='Real -re -c copy RTMPS; configured global cap 10 / origin cap 5; readiness observed through public API')
    save(root/token/'row.json',row);save(root/token/'samples.json',result);save(root/token/'resources.json',resources.rows)
    print('RTMPS result',number,'playable',min(observed),'origins',row['active_by_origin'],flush=True)
    return row


def run(n,context,root):
    root.mkdir(parents=True,exist_ok=True);fixture=provision(n)
    rows=[json.loads(p.read_text()) for p in root.glob('*/row.json')]
    try:
        for number in (1,3,5,7,9,10,11,12):
            if any(r['sources']==number and r['repeat']==1 for r in rows):continue
            rows.append(measure(n,context,root,fixture,number,1));save(root/'runs.json',rows)
        for number in (10,11):
            if any(r['sources']==number and r['repeat']==2 for r in rows):continue
            rows.append(measure(n,context,root,fixture,number,2));save(root/'runs.json',rows)
    finally:
        select(n,fixture,5)
        media.ensure_sources(n)
        time.sleep(30)
    good=[r['sources'] for r in rows if r['accepted']]
    bad=[r['sources'] for r in rows if not r['accepted']]
    save(root/'knee.json',dict(last_accepted_before_failure=max(good) if good else None,
         first_rejected=min(bad) if bad else None,configured_cap=10,origin_cap=5,
         interpretation='Admission threshold; not unbounded CPU capacity. Sources beyond the cap must not become PLAYABLE.'))


if __name__=='__main__':
    n=Nodes(str(ROOT/'infra/cloud/.state/operator'),str(ROOT/'infra/cloud/.state/known_hosts'))
    run(n,prepare(n),ROOT/'test-results/p4-cloud/rtmps')
