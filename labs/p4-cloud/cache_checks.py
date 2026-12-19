#!/usr/bin/env python3
"""Cloud fallback and commit-to-visible freshness, outside the A2 measurement series."""
import json
import time
import uuid

from run import GEN, ROOT, WORK, STATE, Nodes, core_mode, counters, prepare, python, remote_jobs, save, utc


def reads(n,origin,number=10):
    code=f"""import hashlib,json,ssl,time,urllib.request
op=urllib.request.build_opener(urllib.request.ProxyHandler({{}}),urllib.request.HTTPSHandler(context=ssl.create_default_context()))
rows=[]
for i in range({number}):
 t=time.monotonic()
 with op.open({origin + '/api/taxonomy'!r},timeout=5) as response:
  data=json.load(response);status=response.status
 rows.append({{'status':status,'latency_ms':1000*(time.monotonic()-t),'version':data['catalogVersion'],
  'content_sha256':hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()}})
 time.sleep(.1)
print(json.dumps(rows))
"""
    return json.loads(python(n,GEN,code))


def run(n,context,out):
    out.mkdir(parents=True,exist_ok=True)
    core_mode(n,True)
    tag=None
    try:
        initial=reads(n,context['origin'])
        baseline=initial[-1]['content_sha256']
        n.compose('core','stop catalog-cache')
        try:
            before=counters(n);values=reads(n,context['origin']);after=counters(n)
            delta={k:after[k]-v for k,v in before.items()}
            assert all(r['status']==200 and r['content_sha256']==baseline for r in values)
            assert delta['requests_fallback']==len(values) and delta['sql_snapshot']==len(values)
            save(out/'fallback.json',dict(measured_utc=utc(),sha=context['sha'],requests=values,delta=delta,
                                          tls_verified=True,cache_stopped=True))
        finally:
            n.compose('core','up -d --no-deps --no-build --wait --wait-timeout 60 catalog-cache')
        deadline=time.monotonic()+30
        while True:
            before=counters(n);values=reads(n,context['origin']);after=counters(n)
            if after['requests_hit']>before['requests_hit']:break
            if time.monotonic()>deadline:raise RuntimeError('Cache did not recover after restart')
            time.sleep(1)
        save(out/'recovered.json',dict(measured_utc=utc(),requests=values,delta={k:after[k]-v for k,v in before.items()}))

        # A fictitious tag is created inactive, made active, then deactivated.
        # The retained tombstone follows the catalog's no-delete contract. No
        # existing category/tag is renamed and no application service reads foreign SQL.
        tag='tag_'+uuid.uuid4().hex
        changes=[f"INSERT INTO taxonomy.tags(id,name,active) VALUES ('{tag}','Ensayo P4 frescura',FALSE) ON CONFLICT(id) DO NOTHING;",
                 f"UPDATE taxonomy.tags SET active=TRUE WHERE id='{tag}';",
                 f"UPDATE taxonomy.tags SET active=FALSE WHERE id='{tag}';"]
        rows=[]
        current=reads(n,context['origin'],2)[-1]['version']
        for index,change in enumerate(changes):
            token='freshness-'+uuid.uuid4().hex[:12]
            directory=WORK+'/'+token
            expected=current+1
            code=f"""import json,os,ssl,time,urllib.request
from pathlib import Path
p=Path({directory!r});op=urllib.request.build_opener(urllib.request.ProxyHandler({{}}),urllib.request.HTTPSHandler(context=ssl.create_default_context()))
until=time.monotonic()+60;attempts=0
while time.monotonic()<until:
 with op.open({context['origin'] + '/api/taxonomy'!r},timeout=5) as response:data=json.load(response)
 attempts+=1
 if data['catalogVersion']>={expected}:
  result={{'version':data['catalogVersion'],'observed_epoch':time.time(),'attempts':attempts,
   'test_tag_visible':any(x['id']=={tag!r} for x in data['tags'])}};break
 time.sleep(.1)
else:result={{'error':'new version not observed'}}
(p/'result.next').write_text(json.dumps(result));os.replace(p/'result.next',p/'result.json')
"""
            remote_jobs.start(n,GEN,directory,code)
            sql=("BEGIN;\n"+change+"\nSELECT json_build_object('version',catalog_version,'commit_not_before_epoch',extract(epoch FROM clock_timestamp())) FROM taxonomy.catalog_state;\nCOMMIT;\n")
            raw=n.ssh('core','docker exec -i streaming-local-core-db-1 psql -X -qAt -v ON_ERROR_STOP=1 -U core -d core',
                      stdin=sql,label='owned synthetic catalog fixture commit')
            committed=json.loads(next(line for line in raw.splitlines() if line.startswith('{')))
            observed=remote_jobs.result(n,GEN,directory,90)
            assert observed.get('version')==committed['version']==expected
            assert observed['test_tag_visible']==(index==1)
            rows.append({**committed,**observed,'observed_ms':1000*(observed['observed_epoch']-committed['commit_not_before_epoch'])})
            current=expected
        save(out/'freshness.json',dict(sha=context['sha'],measured_utc=utc(),commits=rows,
              scope='Cloud Core/PostgreSQL/Redis through public TLS/WAF path from AWS generator',
              measurement='Upper-bound commit-to-observed time using EC2 UTC clocks and 100 ms polling; includes API round trip',
              retained_test_tag=tag,test_tag_active=False))
    finally:
        if tag:
            n.ssh('core','docker exec -i streaming-local-core-db-1 psql -X -qAt -v ON_ERROR_STOP=1 -U core -d core',
                  stdin=f"UPDATE taxonomy.tags SET active=FALSE WHERE id='{tag}';\n",label='deactivate synthetic freshness tag')
        core_mode(n,False)


if __name__=='__main__':
    n=Nodes(str(ROOT/'infra/cloud/.state/operator'),str(ROOT/'infra/cloud/.state/known_hosts'))
    run(n,prepare(n),ROOT/'test-results/p4-cloud/cache-checks')
