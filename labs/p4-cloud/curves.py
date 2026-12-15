#!/usr/bin/env python3
"""Isolated public-path load curves; a rejected point is never called CPU saturation without evidence."""
import argparse
import hashlib
import json
from pathlib import Path
import statistics
import time
import uuid

from fixture import PRIVATE
from run import GEN, ROOT, WORK, Nodes, k6, prepare, save, utc

# Widely spaced discovery levels, then actual intermediate measurements around
# the first failure. All clients retain TLS verification, WAF and business quotas.
FLOWS = {
    'edge-static': dict(levels=[2, 8, 24, 64, 128, 256, 512, 800], unit='req/s', slo=500, cooldown=8),
    'ssr-channel': dict(levels=[1, 4, 16, 64, 128, 256, 384, 512, 768, 1024], unit='VU + pausa 1 s', slo=2000, cooldown=65),
    'gateway-channel': dict(levels=[1, 4, 16, 64, 128, 256, 512, 800], unit='req/s', slo=500, cooldown=65),
    'taxonomy': dict(levels=[2, 8, 24, 64, 128, 256, 512, 800], unit='req/s', slo=2000, cooldown=65),
    'discovery': dict(levels=[1, 2, 4, 6, 8, 10, 12, 16, 24], unit='req/s', slo=2000, cooldown=65),
    'login': dict(levels=[1, 2, 4, 8, 12, 16, 24, 32, 48, 64], unit='req/s', slo=2000, cooldown=65),
    'stream': dict(levels=[2, 8, 24, 64, 128, 256, 512, 800], unit='req/s', slo=2000, cooldown=65),
    'hls-manifest': dict(levels=[2, 8, 24, 64, 128, 256, 512, 800], unit='req/s', slo=2000, cooldown=8),
    'vod-segment': dict(levels=[2, 8, 24, 64, 128, 256, 512, 800], unit='req/s', slo=2000, cooldown=8),
}


def setup(n, context):
    fixture = json.loads(PRIVATE.read_text())
    steady=fixture.get('steady_indices',[i for i in range(min(6,len(fixture['streams']))) if i!=fixture.get('vod_source_index')])
    active = [fixture['streams'][i] for i in steady]
    public = dict(baseUrl=fixture['baseUrl'], password=fixture['password'], accounts=fixture['accounts'],
                  party=fixture['party'], streams=[{k: s[k] for k in ('streamId', 'sessionId')} for s in active])
    for key in ('vod', 'vodSegmentPath'):
        if key in fixture:
            public[key] = fixture[key]
    n.ssh(GEN, f'cat > {WORK}/fixture.json && chmod 600 {WORK}/fixture.json', stdin=json.dumps(public))
    queries = ROOT / 'contracts/generated/graphql-queries.json'
    n.ssh(GEN, f'cat > {WORK}/queries.json', stdin=queries.read_text())
    n.ssh(GEN, f'cat > {WORK}/http.js', stdin=(ROOT / 'labs/p4-cloud/http.js').read_text())
    configured=n.ssh(GEN,f'test ! -f {WORK}/client-ips.json || cat {WORK}/client-ips.json').strip()
    addresses=json.loads(configured) if configured else [n.inventory[GEN]['private_ip']]
    return dict(**context, workload_sha256=hashlib.sha256((ROOT / 'labs/p4-cloud/http.js').read_bytes()).hexdigest(),
                client_addresses=addresses,
                fixture_accounts=len(public['accounts']), active_streams=len(active),
                design='isolated constant load; warmup 10 s; 120 s per point; repeated boundary points; cooldown')


def accepted(row, spec):
    return row['valid'] > 0 and row['error_pct'] < 1 and row['dropped'] == 0 and row.get('p95_valid_ms',row['p95_ms']) <= spec['slo']


def measure(n, context, root, flow, level, repeat, seconds=120):
    spec = FLOWS[flow]
    token = 'curve-' + uuid.uuid4().hex[:12]
    folder = root / flow / token
    env = dict(P4_FIXTURE=WORK + '/fixture.json', P4_QUERIES=WORK + '/queries.json', P4_FLOW=flow,
               P4_ORIGIN=context['origin'], P4_SECONDS='10', P4_LOAD=str(min(level, 2)), P4_ID=token + '-warm',
               K6_LOCAL_IPS=','.join(context.get('client_addresses',[n.inventory[GEN]['private_ip']])))
    warm=k6(n, root / flow / (token + '-warm'), 'http.js', env, measured=False)
    if warm['metrics']['valid'] == 0:
        raise RuntimeError(flow+' warmup produced no valid responses; fix the functional path before measuring capacity')
    time.sleep(spec['cooldown'])
    started = utc()
    print(started, flow, 'load', level, 'repeat', repeat, flush=True)
    data = k6(n, folder, 'http.js', dict(env, P4_SECONDS=str(seconds), P4_LOAD=str(level), P4_ID=token))
    metrics = data['metrics']
    elapsed = metrics['elapsed_ms'] / 1000
    row = dict(id=token, flow=flow, offered=level, repeat=repeat, unit=spec['unit'],
               measured_s=seconds, started_utc=started, finished_utc=utc(), **metrics,
               offered_per_minute=level*60 if spec['unit']=='req/s' else None,
               valid_rps=metrics['valid'] / elapsed,
               valid_per_minute=metrics['valid'] / elapsed * 60,
               attempted_rps=metrics['requests'] / elapsed,
               attempted_per_minute=metrics['requests'] / elapsed * 60,
               error_pct=100 * metrics['invalid'] / max(1, metrics['requests']),
               slo_ms=spec['slo'], sha=context['sha'],client_ip_count=len(context.get('client_addresses',[1])))
    row['accepted'] = accepted(row, spec)
    row['limiting_signal'] = ('quota' if metrics['http_429'] else 'generator-or-server' if metrics['dropped']
                              else 'functional-or-latency' if not row['accepted'] else 'within-target')
    save(folder / 'row.json', row)
    print('result', flow, level, 'valid/s', round(row['valid_rps'],2), 'p95',row['p95_ms'],
          'errors%',round(row['error_pct'],2), 'dropped',row['dropped'], flush=True)
    return row


def report(folder, spec):
    rows = sorted((json.loads(p.read_text()) for p in folder.glob('*/row.json')), key=lambda r: (r['offered'],r['repeat']))
    save(folder / 'runs.json', rows)
    good = [r['offered'] for r in rows if r['accepted']]
    bad = [r['offered'] for r in rows if not r['accepted']]
    first_bad = min(bad) if bad else None
    below = [v for v in good if first_bad is None or v < first_bad]
    save(folder / 'knee.json', dict(last_accepted_before_failure=max(below) if below else None,
         first_rejected=first_bad, unit=spec['unit'], tested_max=max(r['offered'] for r in rows),
         status='transition-bracketed' if below and bad else 'not-observed' if not bad else 'failed-at-minimum',
         interpretation='SLO/validity transition; distinguish quota, generator saturation and server saturation using metrics',
         error_threshold_pct=1,p95_threshold_ms=spec['slo']))
    return rows


def run(n, context, root, flows):
    context = setup(n, context)
    save(root / 'environment.json', context)
    for flow in flows:
        spec = FLOWS[flow]
        folder = root / flow
        folder.mkdir(parents=True, exist_ok=True)
        rows = [json.loads(p.read_text()) for p in folder.glob('*/row.json')]
        failing = 0
        for level in spec['levels']:
            matching = [r for r in rows if r['offered'] == level and r['repeat'] == 1]
            row = matching[0] if matching else measure(n,context,root,flow,level,1)
            if not matching: rows.append(row)
            report(folder,spec)
            failing = failing+1 if not row['accepted'] else 0
            # Two clearly degraded points establish the upper branch; avoid
            # keeping an already failing deployment under unnecessary traffic.
            if failing >= 2 and len(rows) >= 5:
                break
        bad = sorted(r['offered'] for r in rows if not r['accepted'])
        good = sorted(r['offered'] for r in rows if r['accepted'] and (not bad or r['offered'] < bad[0]))
        if bad and good:
            lo, hi = good[-1], bad[0]
            levels = sorted(set([lo, hi, (lo+hi)//2]))
            for level in levels:
                if level < 1: continue
                # Confirm endpoints and midpoint for two full minutes.
                for repeat in ((2,) if level in (lo,hi) else (1,2)):
                    if not any(r['offered']==level and r['repeat']==repeat for r in rows):
                        rows.append(measure(n,context,root,flow,level,repeat,120))
                        report(folder,spec)
        elif not bad:
            print(flow,'no transition observed through maximum planned level; no invented knee',flush=True)


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--flows',nargs='+',choices=FLOWS,
                   default=['edge-static','ssr-channel','gateway-channel','taxonomy','login','vod-segment'])
    p.add_argument('--out',type=Path,default=ROOT/'test-results/p4-cloud/curves')
    a=p.parse_args()
    n=Nodes(str(ROOT/'infra/cloud/.state/operator'),str(ROOT/'infra/cloud/.state/known_hosts'))
    run(n,prepare(n),a.out,a.flows)
