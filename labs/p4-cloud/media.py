"""Real RTMPS publishers and origin/drain evidence for the static cloud media pool."""
import json
import http.cookiejar
from pathlib import Path
import re
import sys
import time
import uuid
from urllib.parse import urljoin
from urllib.request import HTTPSHandler, HTTPCookieProcessor, ProxyHandler, build_opener
import ssl

from fixture import PRIVATE, prepare as prepare_fixture, save as save_fixture
from client import Client
from run import GEN, ROOT, WORK, python, save, utc

sys.path.insert(0, str(ROOT / "infra/cloud"))
from deploy import HERE, REMOTE, STATE, Nodes
import remote_jobs


def origins(n, drain=None):
    body = json.dumps({"accepting": drain[1]}) if drain else None
    suffix = "/" + drain[0] if drain else ""
    code = f"""import json,subprocess,sys
sys.path.insert(0,{REMOTE + '/infra/cloud'!r})
import state
env=state.read_env()
config='silent\\nshow-error\\nfail-with-body\\ncacert = "/run/secrets/ca.crt"\\nurl = "https://live:8091/internal/streaming/media-origins{suffix}"\\nheader = "Authorization: Bearer '+env['STREAMING_MEDIA_ORIGIN_OPERATOR_TOKEN']+'"\\n'
body={body!r}
if body is not None: config+='request = "PUT"\\nheader = "Content-Type: application/json"\\ndata = '+json.dumps(body)+'\\n'
r=subprocess.run(['docker','exec','-i','streaming-local-live-1','curl','--config','-'],input=config,text=True,capture_output=True)
if r.returncode: raise RuntimeError('Origin operator request failed; credentials withheld')
print(r.stdout or '{{}}')
"""
    return json.loads(python(n, "media", code))


def routing(n):
    code = """import socket
s=socket.create_connection(('127.0.0.1',19999),timeout=3)
s.sendall(b'show sess\\n');s.shutdown(socket.SHUT_WR)
data=b''
while True:
 b=s.recv(65536)
 if not b:break
 data+=b
print(data.decode())
"""
    data = n.ssh("media", "docker exec -i streaming-local-media-router-1 python3 -", stdin=code)
    return {int(port): origin for port, origin in re.findall(r"src=[^\s:]+:(\d+).*?srv=(media-origin-[01])", data)}


def source_code(fixture, ingest, folder):
    return f"""import json,os,signal,subprocess,time
from pathlib import Path
p=Path({folder!r});p.mkdir(exist_ok=True);p.chmod(0o700)
ingest={ingest!r};children={{}};started={{}}
def persist():
 (p/'publishers.next').write_text(json.dumps({{'pids':{{str(k):v.pid for k,v in children.items()}},'active':{{str(k):v.poll() is None for k,v in children.items()}},'started_epoch':started}}))
 os.replace(p/'publishers.next',p/'publishers.json')
def stop(i):
 process=children.pop(i,None)
 if process is not None and process.poll() is None:
  process.terminate()
  try:process.wait(timeout=5)
  except subprocess.TimeoutExpired:process.kill();process.wait()
def start(i):
 stop(i)
 time.sleep(1)
 current=json.loads((p/'streams.json').read_text())
 started[str(i)]=time.time()
 with (p/('source-'+str(i)+'.log')).open('a') as output:
  children[i]=subprocess.Popen(['ffmpeg','-hide_banner','-loglevel','error','-re','-stream_loop','-1','-i',str(p/'source.mp4'),
   '-c','copy','-f','flv','-tls_verify','1','-ca_file','/etc/ssl/certs/ca-certificates.crt','-verifyhost',{ingest.split('://')[1].split(':')[0]!r},
   ingest+'/'+current[i]['streamKey']],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=output)
for i in range(6):start(i)
try:
 until=time.monotonic()+43200
 while time.monotonic()<until and not (p/'stop').exists():
  action=p/'action.json'
  if action.exists():
   data=json.loads(action.read_text());action.unlink()
   for item in data.get('actions',[data]):
    if item['action']=='restart':start(int(item['index']))
    elif item['action']=='stop':stop(int(item['index']))
    elif item['action']=='start':start(int(item['index']))
  persist();time.sleep(.5)
finally:
 for i in list(children):stop(i)
 persist()
"""


def prepare(n, fixture):
    folder = WORK + "/publishers"
    n.ssh(GEN, "command -v ffmpeg >/dev/null || (sudo apt-get update -qq && sudo apt-get install -y -qq ffmpeg >/dev/null)", timeout=300,
          label="publisher dependencies")
    n.ssh(GEN, f"install -d -m 700 {folder}")
    n.ssh(GEN,f'cat > {folder}/streams.json && chmod 600 {folder}/streams.json',
          stdin=json.dumps([{'streamId':s['streamId'],'streamKey':s['streamKey']} for s in fixture['streams']]))
    n.ssh(GEN, f"test -s {folder}/source.mp4 || ffmpeg -hide_banner -loglevel error -f lavfi -i testsrc2=size=1280x720:rate=30 "
               f"-f lavfi -i sine=frequency=1000:sample_rate=48000 -t 20 -c:v libx264 -threads 2 -preset ultrafast "
               f"-g 30 -b:v 2200k -maxrate 2300k -bufsize 4600k -pix_fmt yuv420p -c:a aac -b:a 96k {folder}/source.mp4",
          timeout=90, label="pre-encoded source fixture")
    ingest = "rtmps://" + n.inventory["media"]["public_ip"] + ":11938/live"
    n.ssh(GEN, f"cat > {folder}/driver.py", stdin=source_code(fixture, ingest, folder), label="private publisher configuration")
    n.ssh(GEN, f"rm -f {folder}/stop; nohup flock -n {folder}/driver.lock python3 {folder}/driver.py "
               f">{folder}/driver.stdout 2>{folder}/driver.stderr </dev/null &", label="six real RTMPS sources")
    return folder


def action(n, folder, operation, index):
    payload = json.dumps({"action": operation, "index": index})
    n.ssh(GEN, f"cat > {folder}/action.next && mv {folder}/action.next {folder}/action.json", stdin=payload,
          label="controlled publisher action")


def playable(fixture, timeout=90,indices=None):
    client = Client(fixture["baseUrl"])
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        selected=fixture['streams'] if indices is None else [fixture['streams'][i] for i in indices]
        values = [client.call('/api/streams/' + stream['streamId']) for stream in selected]
        if all(value.get('availability') == 'PLAYABLE' for value in values):
            for stream, value in zip(selected, values):
                stream['sessionId'] = value['sessionId']
            save_fixture(fixture)
            return values
        time.sleep(1)
    raise RuntimeError("Six publishers did not become PLAYABLE; private source logs retained on generator")


def hls_assets(base, path):
    opener = build_opener(ProxyHandler({}),HTTPCookieProcessor(http.cookiejar.CookieJar()),HTTPSHandler(context=ssl.create_default_context()))
    visited, assets = set(), []
    def walk(url, depth=0):
        if depth > 4 or url in visited:
            return
        visited.add(url)
        with opener.open(url, timeout=10) as response:
            data = response.read()
            assert response.status == 200 and data
        if url.split('?')[0].endswith('.m3u8'):
            text=data.decode();assert text.startswith('#EXTM3U')
            init=re.search(r'#EXT-X-MAP:URI="([^"]+)"',text)
            if init:walk(urljoin(url,init.group(1)),depth+1)
            lines=[x for x in text.splitlines() if x and not x.startswith('#')]
            assert lines
            walk(urljoin(url,lines[-1]),depth+1)
        else:
            assets.append(dict(path=url.removeprefix(base),bytes=len(data)))
    walk(urljoin(base,path))
    assert assets
    return assets


def wait_vod(fixture, out, timeout=300,n=None):
    client=Client(fixture['baseUrl'])
    source=fixture['streams'][fixture['vod_source_index']]
    until=time.monotonic()+timeout
    while time.monotonic()<until:
        library=client.call('/api/vods?limit=50')
        vod=next((v for v in library['items'] if v['sessionId']==source['sessionId']
                  and v['processingState']=='READY'),None)
        if vod:break
        time.sleep(3)
    else:raise RuntimeError('Migrated publication did not produce a public READY VOD')
    timeline=client.call('/api/vods/'+vod['vodId']+'/timeline')
    generations=sorted(set(x['sourceGeneration'] for x in timeline['intervals']))
    assert len(generations)>=2, 'The VOD must retain both pre- and post-migration generations'
    assets=hls_assets(fixture['baseUrl'],vod['playbackPath'])
    fixture['vod']=vod
    fixture['vodSegmentPath']=assets[-1]['path']
    save_fixture(fixture)
    save(out/'media-vod.json',dict(vod=vod,timeline=timeline,source_generations=generations,assets=assets,
                                  checked_utc=utc()))
    if n is not None:
        op=build_opener(ProxyHandler({}),HTTPCookieProcessor(http.cookiejar.CookieJar()),HTTPSHandler(context=ssl.create_default_context()))
        master=urljoin(fixture['baseUrl'],vod['playbackPath'])
        with op.open(master,timeout=10) as response:playlist=response.read().decode()
        playlist_url=master
        if '#EXT-X-STREAM-INF' in playlist:
            playlist_url=urljoin(master,next(x for x in playlist.splitlines() if x and not x.startswith('#')))
            with op.open(playlist_url,timeout=10) as response:playlist=response.read().decode()
        segment_paths=[urljoin(playlist_url,x) for x in playlist.splitlines() if x and not x.startswith('#')]
        locations=[]
        for generation in generations:
            interval=next(x for x in timeline['intervals'] if x['sourceGeneration']==generation)
            asset=next((x for x in segment_paths if x.split('/')[-2]==str(generation)),None)
            assert asset,'A confirmed media asset must exist for each source generation'
            locations.append(dict(source_generation=generation,asset_url=asset,
                 media_ms=interval['mediaStartMs']+min(500,interval['durationMs']/2)))
        code=f"""import http.cookiejar,json,re,ssl,subprocess,urllib.request
rows=[]
for point in {locations!r}:
 jar=http.cookiejar.CookieJar()
 op=urllib.request.build_opener(urllib.request.ProxyHandler({{}}),urllib.request.HTTPCookieProcessor(jar),urllib.request.HTTPSHandler(context=ssl.create_default_context()))
 with op.open({fixture['baseUrl'] + vod['playbackPath']!r},timeout=10) as response:response.read()
 cookie='; '.join(c.name+'='+c.value for c in jar)
 result=subprocess.run(['ffmpeg','-hide_banner','-loglevel','error',
  '-tls_verify','1','-ca_file','/etc/ssl/certs/ca-certificates.crt','-verifyhost',{fixture['baseUrl'].split('://')[1].split(':')[0]!r},
  '-headers','Cookie: '+cookie+'\\r\\n',
  '-i',point['asset_url'],'-frames:v','5','-an','-progress','pipe:1','-nostats','-f','null','-'],
  capture_output=True,text=True,timeout=60)
 frames=max([int(x) for x in re.findall(r'^frame=(\\d+)',result.stdout,re.M)] or [0])
 rows.append(dict(point,decoded_frames=frames,exit_code=result.returncode,tls_verified=True))
print(json.dumps(rows))
"""
        decoded=json.loads(python(n,GEN,code))
        assert all(r['exit_code']==0 and r['decoded_frames']>=5 for r in decoded), 'Both source generations must decode actual frames'
        save(out/'media-vod-decoded.json',dict(vod_id=vod['vodId'],generations=decoded,checked_utc=utc(),
                  scope='Decode confirmed segments from both source generations; timeline checked separately'))
    return fixture


def ensure_sources(n):
    fixture=json.loads(PRIVATE.read_text())
    steady=fixture.get('steady_indices',[i for i in range(min(6,len(fixture['streams']))) if i!=fixture.get('vod_source_index')])
    active=[(i,fixture['streams'][i]) for i in steady]
    client=Client(fixture['baseUrl'])
    values=[client.call('/api/streams/'+s['streamId']) for _,s in active]
    if all(v.get('availability')=='PLAYABLE' for v in values):
        for (i,_),value in zip(active,values):fixture['streams'][i]['sessionId']=value['sessionId']
        save_fixture(fixture)
        return fixture
    # A resumed campaign may follow a deliberately stopped publisher driver.
    # End that driver before restarting its own six publishers; keep the saved
    # migration/VOD evidence and stop the VOD source after readiness is restored.
    n.ssh(GEN,f'touch {WORK}/publishers/stop')
    time.sleep(8)
    folder=prepare(n,fixture)
    playable(fixture,indices=range(6))
    action(n,folder,'stop',fixture['vod_source_index'])
    time.sleep(10)
    return fixture


def smoke(n, out):
    fixture = prepare_fixture(n)
    folder = prepare(n, fixture)
    started = utc()
    playable(fixture)
    assets={s['sessionId']:hls_assets(fixture['baseUrl'],'/hls/'+s['sessionId']+'/index.m3u8') for s in fixture['streams']}
    time.sleep(30) # Retain several durable segments before moving the source.
    before = origins(n)
    if sum(x['active'] for x in before['origins']) != 6 or not all(x['active'] > 0 for x in before['origins']):
        raise RuntimeError("Six sources are not distributed across both origins")
    # Correlate transport source ports with HAProxy sessions, without querying foreign SQL
    # or exporting publishing keys from MediaMTX's administrative path inventory.
    status = json.loads(remote_jobs.read(n, GEN, f"cat {folder}/publishers.json"))
    connections = routing(n)
    ss = n.ssh(GEN, "ss -ntp")
    selected = None
    for index, pid in status['pids'].items():
        line = next((line for line in ss.splitlines() if f'pid={pid},' in line and ':11938' in line), '')
        if line:
            parts = line.split()
            port = int(parts[3].rsplit(':', 1)[1])
            if connections.get(port) == 'media-origin-0':
                selected = int(index)
                break
    if selected is None:
        raise RuntimeError("Could not attribute a publisher to the drained origin")
    original = fixture['streams'][selected]['sessionId']
    try:
        origins(n, ('media-origin-0', False))
        time.sleep(3)
        t0 = time.monotonic()
        action(n, folder, 'restart', selected)
        client = Client(fixture['baseUrl'])
        until = time.monotonic() + 25
        while time.monotonic() < until:
            value = client.call('/api/streams/' + fixture['streams'][selected]['streamId'])
            current = origins(n)
            loads = {x['id']:x['active'] for x in current['origins']}
            if value.get('availability') == 'PLAYABLE' and value.get('sessionId') == original and loads['media-origin-1'] > next(x['active'] for x in before['origins'] if x['id']=='media-origin-1'):
                break
            time.sleep(1)
        else:
            raise RuntimeError("Reconnection did not preserve session and move the source generation")
        time.sleep(30)
        after_assets=hls_assets(fixture['baseUrl'],'/hls/'+original+'/index.m3u8')
        evidence = dict(started_utc=started, source_sha=n.ssh('edge',f'git -C {REMOTE} rev-parse HEAD').strip(),
                        before=before, after=current, session_preserved=True, session_id=original,
                        reconnected_stream_id=fixture['streams'][selected]['streamId'], reconnect_seconds=time.monotonic()-t0-30,
                        hls_before=assets,hls_after_reconnect=after_assets)
        save(out/'media-pool.json',evidence)
        fixture['migrated_index']=selected
        save_fixture(fixture)
    finally:
        origins(n, ('media-origin-0', True))
    # End the migrated publication; its VOD must retain both source generations.
    action(n, folder, 'stop', selected)
    fixture['vod_source_index']=selected
    save_fixture(fixture)
    print('Six sources balanced; one reconnected with same session; waiting for its VOD',flush=True)
    return wait_vod(fixture,out,n=n)


if __name__ == '__main__':
    n=Nodes(str(HERE/'.state/operator'),str(HERE/'.state/known_hosts'))
    smoke(n,ROOT/'test-results/p4-cloud')
