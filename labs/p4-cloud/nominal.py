#!/usr/bin/env python3
"""Ten-minute integrated API + real WebSocket + full HLS transport workload in AWS."""
from concurrent.futures import ThreadPoolExecutor
import json
import time
import uuid

from chat_curve import prepare_chat
from curves import setup
from run import GEN, ROOT, WORK, Nodes, Samples, k6, prepare, save, utc


def run(n,context,root):
    context=setup(n,context);prepare_chat(n)
    n.ssh(GEN,f'cat > {WORK}/hls.js',stdin=(ROOT/'labs/p4-cloud/hls.js').read_text())
    root.mkdir(parents=True,exist_ok=True)
    token='nominal-'+uuid.uuid4().hex[:12]
    folder=root/token
    time.sleep(65)
    start=int((time.time()+30)*1000)
    ips=','.join(context['client_addresses'])
    common=dict(BASE_URL=context['origin'],FIXTURE=WORK+'/fixture.json',DURATION_SECONDS='600',
                PROFILE='nominal',START_AT_MS=str(start),SUMMARY_PATH='k6.json',K6_LOCAL_IPS=ips)
    workloads={
        'api':('p3/k6/api.js',common),
        'chat':('p3/k6/chat.js',dict(common,CHAT_RATE='20')),
        'hls-100':('hls.js',dict(P4_FIXTURE=WORK+'/fixture.json',P4_ORIGIN=context['origin'],
                        P4_SECONDS='600',P4_LOAD='100',START_AT_MS=str(start),K6_LOCAL_IPS=ips)),
    }
    print(utc(),'integrated nominal: API 10/s, Chat 20/s, HLS transport 100 viewers, 5 sources, 600 s',flush=True)
    def execute(item):
        name,(script,env)=item
        return name,k6(n,folder/(token+'-'+name),script,env,measured=False)['metrics']
    with Samples(n,660) as samples:
        with ThreadPoolExecutor(3) as pool:
            results=dict(pool.map(execute,workloads.items()))
    save(folder/'resources.json',samples.rows)
    save(folder/'summary.json',dict(start_at_epoch_ms=start,duration_s=600,finished_utc=utc(),
          sha=context['sha'],client_ip_count=len(context['client_addresses']),results=results,
          note='HLS transport reads real complete segments; decoded Firefox first-frame results are reported separately.'))
    save(root/'latest.json',dict(case=token,finished_utc=utc()))


if __name__=='__main__':
    n=Nodes(str(ROOT/'infra/cloud/.state/operator'),str(ROOT/'infra/cloud/.state/known_hosts'))
    run(n,prepare(n),ROOT/'test-results/p4-cloud/nominal')
