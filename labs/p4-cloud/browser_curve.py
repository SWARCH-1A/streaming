#!/usr/bin/env python3
"""Decoded HLS playback in real Firefox on the dedicated AWS generator."""
import hashlib
import io
import json
import tarfile
import time
import uuid

from fixture import PRIVATE
from run import GEN, ROOT, WORK, STATE, Nodes, Samples, prepare, remote_jobs, save, utc


def build(n):
    source=ROOT/'labs/p4-cloud/p3/video'
    payload=io.BytesIO()
    with tarfile.open(fileobj=payload,mode='w:gz') as archive:
        for name in ('Dockerfile','package.json','package-lock.json','players.mjs'):
            archive.add(source/name,arcname=name)
    digest=hashlib.sha256(payload.getvalue()).hexdigest()
    directory=WORK+'/browser-build-'+digest[:12]
    n.ssh(GEN,f'mkdir -p {directory}; tar -xzf - -C {directory}',stdin=payload.getvalue())
    code=f"""import json,subprocess,os
from pathlib import Path
p=Path({directory!r})
with (p/'build.log').open('w') as log:
 r=subprocess.run(['docker','build','-t','vault-tv-p4-browser:local','.'],cwd=p,stdout=log,stderr=subprocess.STDOUT)
result={{'exit_code':r.returncode,'source_sha256':{digest!r}}}
if r.returncode==0:
 result['image_id']=subprocess.check_output(['docker','image','inspect','vault-tv-p4-browser:local','--format','{{{{.Id}}}}'],text=True).strip()
else:result['diagnostic']=(p/'build.log').read_text()[-2000:]
(p/'result.next').write_text(json.dumps(result));os.replace(p/'result.next',p/'result.json')
"""
    remote_jobs.start(n,GEN,directory,code)
    result=remote_jobs.result(n,GEN,directory,1800)
    if result['exit_code']:raise RuntimeError('Browser generator build failed: '+result.get('diagnostic',''))
    return result


def measure(n,context,root,players,repeat,seconds=120):
    token='browser-'+uuid.uuid4().hex[:12]
    directory=WORK+'/'+token
    fixture=json.loads(PRIVATE.read_text())
    steady=fixture.get('steady_indices',[i for i in range(min(6,len(fixture['streams']))) if i!=fixture.get('vod_source_index')])
    streams=[{'sessionId':fixture['streams'][i]['sessionId']} for i in steady]
    ca=n.ssh('edge',f'cat {STATE}/ca.crt')
    print(utc(),'Firefox players',players,'repeat',repeat,flush=True)
    code=f"""import json,os,subprocess,time,threading
from pathlib import Path
p=Path({directory!r});p.mkdir(exist_ok=True);p.chmod(0o700)
(p/'fixture.json').write_text(json.dumps({{'baseUrl':{context['origin']!r},'streams':{streams!r}}}))
(p/'ca.crt').write_text({ca!r})
(p/'config.json').write_text(json.dumps({{'baseUrl':{context['origin']!r},'caFile':'/case/ca.crt','fixtureFile':'/case/fixture.json'}}))
def cpu():return [int(x) for x in Path('/proc/stat').read_text().splitlines()[0].split()[1:]]
cpu_before=cpu();samples=[];done=threading.Event()
def sample():
 while not done.wait(1):
  mem={{k:int(v.split()[0]) for k,v in (s.split(':',1) for s in Path('/proc/meminfo').read_text().splitlines())}}
  samples.append({{'epoch':time.time(),'available_kib':mem['MemAvailable'],'load1':os.getloadavg()[0]}})
thread=threading.Thread(target=sample,daemon=True);thread.start()
args=['docker','run','--rm','--network','host','--shm-size','1g','--name',{token!r},
 '-v',str(p)+':/case','-v',str(p/'config.json')+':/work/config.json:ro',
 '-e','PLAYERS={players}','-e','VIDEO_OUTPUT=/case/video.json','-e','VIDEO_CONTROL=/case/control.json',
 '-e','VIDEO_READY=/case/ready.json','vault-tv-p4-browser:local']
with (p/'console.log').open('w') as log:
 child=subprocess.Popen(args,stdout=log,stderr=subprocess.STDOUT)
 until=time.monotonic()+300
 while not (p/'ready.json').exists() and child.poll() is None and time.monotonic()<until:time.sleep(.2)
 if (p/'ready.json').exists():
  (p/'control.json').write_text(json.dumps({{'startAtMs':int((time.time()+3)*1000),'seconds':{seconds}}}))
 try:status=child.wait(timeout={seconds+180})
 except subprocess.TimeoutExpired:
  subprocess.run(['docker','stop','-t','15',{token!r}],stdout=subprocess.DEVNULL);status=124
done.set();thread.join();delta=[a-b for a,b in zip(cpu(),cpu_before)]
data=json.loads((p/'video.json').read_text()) if (p/'video.json').exists() else {{'failureCounts':{{'driver-no-report':1}},'thresholdsPass':False}}
data.update(generator_host_busy_percent=100*(1-(delta[3]+delta[4])/max(1,sum(delta[:8]))),
 generator_host_samples=samples,exit_code=status,generator={GEN!r},measured_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
(p/'result.next').write_text(json.dumps(data));os.replace(p/'result.next',p/'result.json')
"""
    remote_jobs.start(n,GEN,directory,code)
    with Samples(n,seconds+180) as samples:
        result=remote_jobs.result(n,GEN,directory,seconds+600)
    folder=root/token
    save(folder/'video.json',result);save(folder/'resources.json',samples.rows)
    frames=sorted(result.get('firstFramesMs',[]))
    def percentile(q):
        if not frames:return None
        index=(len(frames)-1)*q;lo=int(index);hi=min(lo+1,len(frames)-1)
        return frames[lo]+(frames[hi]-frames[lo])*(index-lo)
    row=dict(id=token,players=players,repeat=repeat,seconds=seconds,started=len(frames),
             p50_ms=percentile(.5),p95_ms=percentile(.95),p99_ms=percentile(.99),
             mbps=result.get('hlsBytes',0)*8/1e6/seconds,failures=result.get('failureCounts',{}),
             accepted=result['thresholdsPass'],generator_host_busy_percent=result['generator_host_busy_percent'],
             browser=result.get('browser'),sha=context['sha'],finished_utc=utc(),exit_code=result['exit_code'],client_ip_count=1,
             http_429=result.get('httpStatuses',{}).get('429',0),
             generator_min_available_kib=min((r['available_kib'] for r in result.get('generator_host_samples',[])),default=None))
    row['generator_limited']=(row['generator_host_busy_percent']>=85 or row['exit_code']==137
                              or (row['generator_min_available_kib'] is not None and row['generator_min_available_kib']<512*1024))
    row['limiting_signal']='quota' if row['http_429'] else 'generator' if row['generator_limited'] else 'within-target' if row['accepted'] else 'playback-or-server'
    save(folder/'row.json',row)
    print('Firefox result',players,'started',len(frames),'p95',row['p95_ms'],'pass',row['accepted'],
          'generator busy%',round(row['generator_host_busy_percent'],1),flush=True)
    time.sleep(15)
    return row


def run(n,context,root):
    root.mkdir(parents=True,exist_ok=True);save(root/'generator.json',build(n))
    rows=[json.loads(p.read_text()) for p in root.glob('*/row.json')]
    failures=0
    for players in (1,5,10,20,40,60,80,100):
        matching=[r for r in rows if r['players']==players and r['repeat']==1]
        row=matching[0] if matching else measure(n,context,root,players,1)
        if not matching:rows.append(row)
        save(root/'runs.json',rows)
        failures=failures+1 if not row['accepted'] else 0
        # A decoding-bound generator cannot establish a server capacity knee.
        if failures>=2 or (row['generator_limited'] and not row['accepted']):break
    bad=sorted(r['players'] for r in rows if not r['accepted'])
    good=sorted(r['players'] for r in rows if r['accepted'] and (not bad or r['players']<bad[0]))
    if bad and good:
        for players in sorted(set([good[-1],(good[-1]+bad[0])//2,bad[0]])):
            if not any(r['players']==players and r['repeat']==2 for r in rows):
                rows.append(measure(n,context,root,players,2));save(root/'runs.json',rows)
    save(root/'knee.json',dict(last_accepted_before_failure=good[-1] if good else None,
        first_rejected=bad[0] if bad else None,tested_max=max(r['players'] for r in rows),
        generator_limited=any(r['generator_limited'] and not r['accepted'] for r in rows),
        interpretation='Real decoded 720p30 HLS plus leases/heartbeats. Generator-limited failures do not prove server saturation.'))


if __name__=='__main__':
    n=Nodes(str(ROOT/'infra/cloud/.state/operator'),str(ROOT/'infra/cloud/.state/known_hosts'))
    run(n,prepare(n),ROOT/'test-results/p4-cloud/browser')
