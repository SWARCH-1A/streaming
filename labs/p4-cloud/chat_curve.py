#!/usr/bin/env python3
"""Real WebSocket fan-out curve at 20 messages/s, preserving the per-account quota."""
import json
from pathlib import Path
import time
import uuid

from curves import setup
from run import GEN, ROOT, WORK, Nodes, k6, prepare, save, utc


def prepare_chat(n):
    n.ssh(GEN, f'mkdir -p {WORK}/p3/k6 {WORK}/p3/data')
    for name in ('common.js','chat.js','api.js'):
        n.ssh(GEN,f'cat > {WORK}/p3/k6/{name}',stdin=(ROOT/'labs/p4-cloud/p3/k6'/name).read_text())
    n.ssh(GEN,f'cat > {WORK}/p3/data/graphql-queries.json',
          stdin=(ROOT/'contracts/generated/graphql-queries.json').read_text())
    code=f"""import json
from pathlib import Path
p=Path({WORK + '/fixture.json'!r});data=json.loads(p.read_text());data['streams']=data['streams'][:1]
Path({WORK + '/chat-fixture.json'!r}).write_text(json.dumps(data))
Path({WORK + '/chat-fixture.json'!r}).chmod(0o600)
"""
    n.ssh(GEN,'python3 -',stdin=code)


def values(data,key):
    return data.get('metrics',{}).get(key,{}).get('values',{})


def count(data,key):
    return values(data,key).get('count',0)


def measure(n,context,root,readers,repeat,seconds=120,cooldown=65,start_at_ms=None):
    token='chat-'+uuid.uuid4().hex[:12]
    time.sleep(cooldown)
    delay=max(15,int(readers*.04)+10)
    env=dict(BASE_URL=context['origin'],FIXTURE=WORK+'/chat-fixture.json',DURATION_SECONDS=str(seconds),
             CHAT_RATE='20',CHAT_OBSERVERS=str(readers),SUMMARY_PATH='k6.json',
             START_AT_MS=str(start_at_ms or int((time.time()+delay)*1000)))
    print(utc(),'chat readers',readers,'repeat',repeat,flush=True)
    # Sampling includes readiness; metric latencies cover only scheduled messages.
    data=k6(n,root/token,'p3/k6/chat.js',env)
    m=data['metrics']
    row=dict(id=token,readers=readers,repeat=repeat,seconds=seconds,rate=20,senders=25,
             sent=count(m,'chat_sent'),acks=count(m,'chat_ack'),delivered=count(m,'chat_observer_deliveries'),
             missing_ack=count(m,'chat_missing_ack'),missing_delivery=count(m,'chat_observer_missing_deliveries'),
             duplicates=count(m,'chat_duplicates'),transport_errors=count(m,'chat_transport_errors'),
             generator_late=count(m,'chat_generator_late'),ready=count(m,'chat_ready_at_start'),
             p50_ms=values(m,'chat_observer_delivery_ms').get('med'),
             p95_ms=values(m,'chat_observer_delivery_ms').get('p(95)'),
             p99_ms=values(m,'chat_observer_delivery_ms').get('p(99)'),
             ack_p95_ms=values(m,'chat_ack_ms').get('p(95)'),
             generator_cpu_percent=m['generator_cpu_percent'],
             generator_host_busy_percent=m.get('generator_active_busy_percent',m.get('generator_host_busy_percent')),
             generator_peak_rss_kib=m['generator_peak_rss_kib'],sha=context['sha'],finished_utc=utc())
    expected=row['sent']*readers
    row['delivery_error_pct']=100*(expected-row['delivered'])/max(1,expected)
    row['delivered_per_s']=row['delivered']/seconds
    row['delivered_per_minute']=row['delivered']/seconds*60
    row['accepted']=(row['ready']==readers+25 and row['sent']>=seconds*20-1 and row['p95_ms'] is not None
                     and row['p95_ms']<=1000 and not any(row[k] for k in
                         ('missing_ack','missing_delivery','duplicates','transport_errors','generator_late')))
    save(root/token/'row.json',row)
    print('chat result',readers,'p95',row['p95_ms'],'lost',row['missing_delivery'],'pass',row['accepted'],flush=True)
    return row


def run(n,context,root):
    setup(n,context);prepare_chat(n);root.mkdir(parents=True,exist_ok=True)
    rows=[json.loads(p.read_text()) for p in root.glob('*/row.json')]
    failures=0
    for readers in (1,5,10,25,50,100,200,400,800):
        matching=[r for r in rows if r['readers']==readers and r['repeat']==1]
        row=matching[0] if matching else measure(n,context,root,readers,1)
        if not matching:rows.append(row)
        save(root/'runs.json',rows)
        failures=failures+1 if not row['accepted'] else 0
        if failures>=2 and len(rows)>=5:break
    bad=sorted(r['readers'] for r in rows if not r['accepted'])
    good=sorted(r['readers'] for r in rows if r['accepted'] and (not bad or r['readers']<bad[0]))
    if bad and good:
        for readers in sorted(set([good[-1],(good[-1]+bad[0])//2,bad[0]])):
            for repeat in (2,):
                if not any(r['readers']==readers and r['repeat']==repeat for r in rows):
                    rows.append(measure(n,context,root,readers,repeat,120));save(root/'runs.json',rows)
    save(root/'knee.json',dict(last_accepted_before_failure=good[-1] if good else None,
        first_rejected=bad[0] if bad else None,tested_max=max(r['readers'] for r in rows),
        status='transition-bracketed' if bad and good else 'not-observed' if not bad else 'failed-at-minimum',
        interpretation='20 real messages/s; delivered to every observer; CPU and generator lateness determine attribution'))


if __name__=='__main__':
    n=Nodes(str(ROOT/'infra/cloud/.state/operator'),str(ROOT/'infra/cloud/.state/known_hosts'))
    run(n,prepare(n),ROOT/'test-results/p4-cloud/chat')
