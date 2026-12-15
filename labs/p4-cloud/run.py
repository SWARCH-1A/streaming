#!/usr/bin/env python3
"""Run A1/A2 on the cloud candidate with a separate k6 generator and per-node evidence."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import statistics
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "infra/cloud"))
from deploy import Nodes, REMOTE, STATE, stage_state
import remote_jobs

spec = importlib.util.spec_from_file_location("correlation", ROOT / "labs/p4-a1/k6-lan/recoger.py")
correlation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(correlation)
sys.path.insert(0, str(ROOT / "labs/p4-a2"))
import catalog_bench

GEN = "load-http"
WORK = "/opt/vault/perf"


def utc():
    return datetime.now(timezone.utc).isoformat()


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def python(n, node, code):
    return n.ssh(node, "python3 -", stdin=code, label="performance operation")


def prepare(n):
    edge, media = n.inventory["edge"], n.inventory["media"]
    hosts = {edge["public_host"]: edge["private_ip"], media["public_host"]: media["private_ip"]}
    code = ("from pathlib import Path\np=Path('/etc/hosts')\n"
            "text='\\n'.join(x for x in p.read_text().splitlines() if not x.endswith('# vault-tv-p4'))+'\\n'\n"
            f"hosts={hosts!r}\n"
            "p.write_text(text+''.join(ip+' '+name+' # vault-tv-p4\\n' for name,ip in hosts.items()))\n")
    n.ssh(GEN, "sudo python3 -", stdin=code, label="private generator DNS")
    for node, port in ((edge, 3445), (media, 11938)):
        rule = (f"OUTPUT -d {node['public_ip']}/32 -p tcp --dport {port} -j DNAT "
                f"--to-destination {node['private_ip']}:{port}")
        n.ssh(GEN, f"sudo iptables -t nat -C {rule} 2>/dev/null || sudo iptables -t nat -A {rule}",
              label="private test routing")
    n.ssh(GEN, f"mkdir -p {WORK} && chmod 700 {WORK}")
    n.ssh(GEN, f"cat > {WORK}/explore.js", stdin=(ROOT / "labs/p4-cloud/explore.js").read_text())
    n.ssh(GEN, f"cat > {WORK}/catalog.js", stdin=(ROOT / "labs/p4-a2/catalog.js").read_text())
    if n.ssh(GEN, "command -v k6 || true").strip() == "":
        n.ssh(GEN, "docker pull grafana/k6:2.4.0 >/dev/null && "
                   "id=$(docker create grafana/k6:2.4.0) && "
                   "docker cp \"$id\":/usr/bin/k6 /tmp/vault-k6 && docker rm \"$id\" >/dev/null && "
                   "sudo install -m 755 /tmp/vault-k6 /usr/local/bin/k6 && rm /tmp/vault-k6", timeout=300)
    version = n.ssh(GEN, "k6 version").strip()
    origin = "https://" + edge["public_host"] + ":3445"
    ca = n.ssh("edge", f"cat {STATE}/ca.crt")
    context = dict(origin=origin, sha=n.ssh("edge", f"git -C {REMOTE} rev-parse HEAD").strip(),
                   k6=version, ca_sha256=hashlib.sha256(ca.encode()).hexdigest(),
                   generator=GEN, hardware="8 x m7i-flex.large; 2 vCPU/8 GiB each; us-east-2a",
                   started_utc=utc())
    context["harness_sha256"] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    context["topology_sha256"] = hashlib.sha256((ROOT / "infra/cloud/topology.json").read_bytes()).hexdigest()
    return context


def request(n, context, route):
    code = ("import json,ssl,urllib.request\n"
            f"c=ssl.create_default_context();c.load_verify_locations(cafile={STATE + '/ca.crt'!r})\n"
            "op=urllib.request.build_opener(urllib.request.ProxyHandler({}),urllib.request.HTTPSHandler(context=c))\n"
            f"with op.open({context['origin'] + route!r},timeout=10) as r: print(json.dumps(json.load(r)))\n")
    return json.loads(python(n, GEN, code))


class Samples:
    def __init__(self, n, seconds=60):
        self.n, self.rows = n, []
        self.seconds = seconds
        self.directory = WORK + "/stats-" + uuid.uuid4().hex[:12]
        self.nodes = [x for x in n.topology['nodes'] if x != GEN]

    def __enter__(self):
        def start(node):
            code = f"""import json,os,subprocess,time
from pathlib import Path
p=Path({self.directory!r});rows=[];until=time.monotonic()+{self.seconds + 90}
while time.monotonic()<until and not (p/'stop').exists():
 epoch=time.time()
 ids=subprocess.check_output(['docker','ps','-q','--filter','label=com.docker.compose.project=streaming-local'],text=True).split()
 data=subprocess.check_output(['docker','stats','--no-stream','--format','{{{{json .}}}}',*ids],text=True,timeout=15)
 rows.extend(dict(epoch=epoch,node={node!r},**json.loads(line)) for line in data.splitlines() if line.startswith('{{'))
 time.sleep(5)
(p/'result.next').write_text(json.dumps({{'rows':rows}}));os.replace(p/'result.next',p/'result.json')
"""
            remote_jobs.start(self.n, node, self.directory, code)
        with ThreadPoolExecutor(7) as pool:
            list(pool.map(start, self.nodes))
        return self

    def __exit__(self, *args):
        def finish(node):
            remote_jobs.read(self.n, node, f"touch {self.directory}/stop")
            return remote_jobs.result(self.n, node, self.directory, 180)["rows"]
        with ThreadPoolExecutor(7) as pool:
            for rows in pool.map(finish, self.nodes):
                self.rows.extend(rows)


def k6(n, folder, script, env, measured=True, after=None):
    remote = WORK + "/" + folder.name
    environment = dict(env, SSL_CERT_FILE=STATE + "/ca.crt")
    code = f"""import json,os,subprocess,time,threading
from pathlib import Path
p=Path({remote!r});p.mkdir(exist_ok=True)
env={{k:v for k,v in os.environ.items() if not k.startswith('K6_') and k.lower() not in ('http_proxy','https_proxy','all_proxy')}}
env.update({environment!r})
(p/'config.json').write_text('{{}}')
def cpu():return [int(x) for x in Path('/proc/stat').read_text().splitlines()[0].split()[1:]]
def network():
 lines=Path('/proc/net/dev').read_text().splitlines()[2:]
 return {{line.split(':')[0].strip():[int(x) for x in line.split(':')[1].split()] for line in lines if not line.strip().startswith('lo:')}}
host=[];done=threading.Event();cpu_before=cpu();net_before=network()
def sample():
 while not done.wait(1):
  mem={{key:int(value.split()[0]) for key,value in (line.split(':',1) for line in Path('/proc/meminfo').read_text().splitlines())}}
  host.append({{'epoch':time.time(),'available_kib':mem['MemAvailable'],'load1':os.getloadavg()[0],'cpu_ticks':cpu()}})
monitor=threading.Thread(target=sample,daemon=True);monitor.start()
t=time.monotonic();epoch=time.time()
with (p/'console.log').open('w') as output:
 child=subprocess.Popen(['k6','run','--quiet','--no-usage-report','--config','config.json',{WORK + '/' + script!r}],cwd=p,env=env,stdout=output,stderr=subprocess.STDOUT)
 _,status,usage=os.wait4(child.pid,0)
done.set();monitor.join();cpu_after=cpu();net_after=network()
summary=json.loads((p/{'summary.json' if script == 'explore.js' else 'k6.json'!r}).read_text())
summary['generator_cpu_percent']=100*(usage.ru_utime+usage.ru_stime)/(time.monotonic()-t)
summary['generator_peak_rss_kib']=usage.ru_maxrss
summary['generator_elapsed_s']=time.monotonic()-t
summary['generator_start_epoch']=epoch
summary['generator_end_epoch']=time.time()
summary['k6_exit_code']=os.waitstatus_to_exitcode(status)
delta=[a-b for a,b in zip(cpu_after,cpu_before)]
summary['generator_host_busy_percent']=100*(1-(delta[3]+delta[4])/max(1,sum(delta[:8])))
summary['generator_host_steal_percent']=100*delta[7]/max(1,sum(delta[:8]))
active_from=float(env.get('START_AT_MS',epoch*1000))/1000
active=[r for r in host if r['epoch']>=active_from]
if len(active)>1:
 d=[a-b for a,b in zip(active[-1]['cpu_ticks'],active[0]['cpu_ticks'])]
 summary['generator_active_busy_percent']=100*(1-(d[3]+d[4])/max(1,sum(d[:8])))
summary['generator_host_min_available_kib']=min((r['available_kib'] for r in host),default=None)
summary['generator_network_bytes']={{name:{{'received':value[0]-net_before.get(name,[0]*16)[0],
 'sent':value[8]-net_before.get(name,[0]*16)[8]}} for name,value in net_after.items()}}
summary['generator_host_samples']=host
result={{'metrics':summary,'log':(p/'console.log').read_text()}}
(p/'result.next').write_text(json.dumps(result))
os.replace(p/'result.next',p/'result.json')
"""
    folder.mkdir(parents=True, exist_ok=True)
    expected_seconds = int(env.get("DURATION_SECONDS", env.get("P4_SECONDS", env.get("A2_SECONDS", env.get("A1_SEGUNDOS", "60")))))
    remote_jobs.start(n, GEN, remote, code)
    if measured:
        with Samples(n, expected_seconds) as samples:
            data = remote_jobs.result(n, GEN, remote, expected_seconds + 180)
            if after is not None:
                data["counter_after"] = after()
        rows = [r for r in samples.rows if data["metrics"]["generator_start_epoch"] - 2 <= r["epoch"] <= data["metrics"]["generator_end_epoch"]]
        save(folder / "resources.json", rows)
    else:
        data = remote_jobs.result(n, GEN, remote, expected_seconds + 180)
        if after is not None:
            data["counter_after"] = after()
    save(folder / "k6.json", data["metrics"])
    return data


def replicas(n, count):
    if count == 2:
        n.compose("app-b", "up -d --no-deps --no-build --wait --wait-timeout 60 gateway-2")
    code = (f"import sys;sys.path.insert(0,{REMOTE + '/infra/cloud'!r})\nimport state\n"
            f"(state.STATE/'Caddyfile').write_text(state.MANAGE['render_proxy']({count}))\n"
            f"(state.STATE/'Caddyfile.mobile').write_text(state.MANAGE['render_mobile_proxy']({count}))\n")
    python(n, "edge", code)
    n._labels = None
    n.compose("edge", "up -d --no-deps --no-build --wait --wait-timeout 60 proxy proxy-mobile")
    if count == 1:
        n.compose("app-b", "stop gateway-2")
    time.sleep(8)


def core_mode(n, enabled):
    code = (f"import sys;sys.path.insert(0,{REMOTE + '/infra/cloud'!r})\nimport state\n"
            f"e=state.read_env();e.update(CATALOG_CACHE_ENABLED={str(enabled).lower()!r},CATALOG_METRICS_ENABLED='true');state.write_env(e)\n")
    python(n, "edge", code)
    stage_state(n)
    n.compose("core", "up -d --no-deps --no-build --wait --wait-timeout 180 core")


def logs(n, service, since):
    node = n.placement[service]
    return remote_jobs.read(n, node, f"docker logs --since {shlex.quote(since)} streaming-local-{service}-1 2>&1").splitlines()


def a1(n, context, root, pilot):
    out = root / ("pilot" if pilot else "A1")
    out.mkdir(parents=True, exist_ok=True)
    all_rows = json.loads((out / "runs.json").read_text()) if (out / "runs.json").exists() else []
    time.sleep(65)
    repeats = 1 if pilot else 3
    rates = (8, 12) if pilot else (8, 10, 12)
    fixture = request(n, context, "/api/screens/explore")
    assert fixture["meta"]["partial"] is False
    snapshot = {k: fixture[k] for k in ("discovery", "vods")}
    snapshot["discovery"].get("data", {}).get("streams", {}).pop("generatedAtUtc", None)
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    try:
        for repeat in range(1, repeats + 1):
            for count in ((1, 2) if repeat % 2 else (2, 1)):
                replicas(n, count)
                for rate in rates:
                    if any(row["replicas"] == count and row["tasa"] == rate and row["repeticion"] == repeat for row in all_rows):
                        continue
                    token = "a1-" + uuid.uuid4().hex[:12]
                    folder = out / token
                    print(utc(), "A1", "pilot" if pilot else "formal", count, rate, repeat, flush=True)
                    # Clear the complete sliding Discovery quota before every measured level.
                    warm_env = dict(A1_ID=token + "-warm", A1_ORIGEN=context["origin"], A1_TASA="3",
                                    A1_SEGUNDOS="20", A1_RESULTADO="summary.json")
                    warm = k6(n, out / (token + "-warm"), "explore.js", warm_env, measured=False)
                    if warm["metrics"]["completas"] == 0:
                        raise RuntimeError("A1 warmup has no complete responses; check TLS and providers before measuring")
                    time.sleep(65)
                    started = utc()
                    env = dict(warm_env, A1_ID=token, A1_TASA=str(rate), A1_SEGUNDOS="60")
                    data = k6(n, folder, "explore.js", env)
                    partial = [{"id": a, "seccion": b} for a, b in re.findall(r'A1_PARTIAL ([\w.-]+) (discovery|vod|ambos|otra)', data["log"])]
                    case = dict(id=token, sha=context["sha"], replicas=count, origen=context["origin"],
                                huella_ca=context["ca_sha256"], fixture_sha256=digest, k6=context["k6"],
                                ventana_s=60, inicio_utc=started, fin_utc=utc(), repeticion=repeat,
                                tasa_ofrecida=rate, metricas=data["metrics"], parciales=partial)
                    result = correlation.correlate(case, logs(n, "core", started),
                        {s: logs(n, s, started) for s in ("gateway", "gateway-2")[:count]})
                    save(folder / "case.json", case)
                    save(folder / "correlation.json", result)
                    all_rows.append(result["fila"])
                    save(out / "runs.json", all_rows)
                    save(out / "comparison.json", correlation.compare(all_rows))
    finally:
        replicas(n, 2)


def counters(n):
    code = (f"import sys,json,subprocess;sys.path.insert(0,{REMOTE + '/labs/p4-a2'!r})\n"
            "from catalog_bench import metrics\n"
            "cid=subprocess.check_output(['docker','ps','-q','--filter','label=com.docker.compose.project=streaming-local','--filter','label=com.docker.compose.service=core'],text=True).strip()\n"
            "print(json.dumps(metrics(cid)))\n")
    return json.loads(python(n, "core", code))


def a2(n, context, root, repeats=1):
    out = root / "A2"
    out.mkdir(parents=True, exist_ok=True)
    replicas(n, 2)
    fixture = request(n, context, "/api/taxonomy")
    digest = hashlib.sha256(json.dumps(fixture, sort_keys=True).encode()).hexdigest()
    save(out / "catalog.json", fixture)
    n.ssh(GEN, f"cat > {WORK}/catalog.json", stdin=json.dumps(fixture))
    metadata = dict(sha=context["sha"], dirty=False, dataset_sha256=digest, origin=context["origin"],
                    replicas=2, k6_version=context["k6"], warmup_s=30, duration_s=120, pause_ms=500,
                    generator=GEN, hardware=context["hardware"])
    save(out / "series.json", metadata)
    try:
        for repeat in range(1, repeats+1):
            for enabled in ((False, True) if repeat % 2 else (True, False)):
                core_mode(n, enabled)
                mode = "hot" if enabled else "off"
                for level in (1, 5, 10, 25):
                    if any(json.loads(path.read_text()).get('mode') == mode
                           and json.loads(path.read_text()).get('vus') == level
                           and json.loads(path.read_text()).get('repeat') == repeat
                           for path in out.glob('*/row.json')):
                        continue
                    token = "a2-" + uuid.uuid4().hex[:12]
                    folder = out / token
                    print(utc(), "A2", mode, level, repeat, flush=True)
                    env = dict(A2_ORIGIN=context["origin"], A2_FIXTURE=WORK + "/catalog.json", A2_MODE=mode,
                               A2_VUS=str(level), A2_SECONDS="30", A2_PAUSE_MS="500", A2_CASE=token + "-warm")
                    k6(n, out / (token + "-warm"), "catalog.js", env, measured=False)
                    counter_started = utc()
                    before = counters(n)
                    data = k6(n, folder, "catalog.js", dict(env, A2_SECONDS="120", A2_CASE=token), after=lambda: counters(n))
                    result = data["metrics"]
                    after = data["counter_after"]
                    delta = {key: after[key] - value for key, value in before.items()}
                    counted = sum(delta["requests_" + name] for name in ("hit", "miss", "bypass", "fallback"))
                    consistent = (all(value >= 0 for value in delta.values()) and result["valid"] <= counted <= result["requests"] - result["http_429"]
                                  and (delta["requests_hit"] > 0 if enabled else delta["requests_bypass"] == counted))
                    result.update(valid_rps=result["valid"] / (result["elapsed_ms"] / 1000),
                                  error_rate=(result["requests"] - result["valid"]) / result["requests"])
                    save(folder / "metrics.json", dict(before=before, after=after, delta=delta,
                                                       counter_started_utc=counter_started, counter_finished_utc=utc()))
                    save(folder / "row.json", dict(case=token, **metadata, mode=mode, vus=level, repeat=repeat,
                         **result, **delta, consistent=consistent, sql_per_valid=(delta["sql_snapshot"] + delta["sql_version"]) / result["valid"] if result["valid"] else None,
                         hit_rate=delta["requests_hit"] / counted if counted else None))
                    catalog_bench.report(out)
                if enabled:
                    if any(json.loads(path.read_text()).get('mode') == 'cold'
                           and json.loads(path.read_text()).get('repeat') == repeat
                           for path in out.glob('*/row.json')):
                        continue
                    time.sleep(6)
                    token = "a2-cold-" + uuid.uuid4().hex[:10]
                    folder = out / token
                    before = counters(n)
                    env = dict(A2_ORIGIN=context["origin"], A2_FIXTURE=WORK + "/catalog.json", A2_MODE="cold",
                               A2_VUS="1", A2_SECONDS="1", A2_PAUSE_MS="0", A2_CASE=token)
                    data = k6(n, folder, "catalog.js", env, measured=False, after=lambda: counters(n))
                    result = data["metrics"]
                    after = data["counter_after"]
                    delta = {key: after[key] - value for key, value in before.items()}
                    consistent = result["valid"] == delta["sql_snapshot"] == delta["requests_miss"] == 1
                    result.update(valid_rps=result["valid"] / (result["elapsed_ms"] / 1000),
                                  error_rate=(result["requests"] - result["valid"]) / result["requests"])
                    save(folder / "metrics.json", dict(before=before, after=after, delta=delta))
                    save(folder / "row.json", dict(case=token, **metadata, mode="cold", vus=1, repeat=repeat,
                         **result, **delta, consistent=consistent,
                         sql_per_valid=(delta["sql_snapshot"] + delta["sql_version"]), hit_rate=0))
                    catalog_bench.report(out)
    finally:
        core_mode(n, False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "pilot", "a1", "a2"))
    parser.add_argument("--out", type=Path, default=ROOT / "test-results/p4-cloud")
    parser.add_argument('--a2-repeats',type=int,choices=(1,2,3),default=1,
                        help='one paired A2 round (eight load points); use three only for the extended protocol')
    args = parser.parse_args()
    n = Nodes(str(ROOT / "infra/cloud/.state/operator"), str(ROOT / "infra/cloud/.state/known_hosts"))
    context = prepare(n)
    save(args.out / "environment.json", context)
    if args.action == "pilot":
        a1(n, context, args.out, True)
    elif args.action == "a1":
        a1(n, context, args.out, False)
    elif args.action == "a2":
        a2(n, context, args.out,args.a2_repeats)
    save(args.out / (args.action + '-complete.json'),dict(finished_utc=utc(),sha=context['sha']))
    print("Saved", args.out, flush=True)


if __name__ == "__main__":
    main()
