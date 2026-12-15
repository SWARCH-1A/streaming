import http from 'k6/http';
import exec from 'k6/execution';
import { sleep } from 'k6';
import { Counter, Trend } from 'k6/metrics';

const fixture = JSON.parse(open(__ENV.P4_FIXTURE));
const queries = JSON.parse(open(__ENV.P4_QUERIES));
const kind = __ENV.P4_FLOW;
const base = __ENV.P4_ORIGIN;
const seconds = Number(__ENV.P4_SECONDS || 24);
const load = Number(__ENV.P4_LOAD || 2);
const closed = ['ssr-explore', 'ssr-channel', 'ssr-gradual'].includes(kind);
const valid = new Counter('p4_valid');
const invalid = new Counter('p4_invalid');
const limited = new Counter('p4_429');
const unavailable = new Counter('p4_partial');
const attempts = new Counter('p4_attempts');
const latency = new Trend('p4_latency_ms', true);
const validLatency = new Trend('p4_valid_latency_ms', true);
const statusCounters = {};
for (const status of [0,200,206,400,401,403,404,408,409,410,429,500,502,503,504,'other']) statusCounters[status]=new Counter('p4_status_'+status);
let csrf;
export const options = {
  insecureSkipTLSVerify: false, maxRedirects: 0, noCookiesReset: true,
  scenarios: { measured: closed ? { executor: 'constant-vus', vus: load, duration: seconds + 's', gracefulStop: '10s' }
    : { executor: 'constant-arrival-rate', rate: load, timeUnit: '1s', duration: seconds + 's', preAllocatedVUs: Math.max(8, load), maxVUs: Math.max(32, load * 3), gracefulStop: '10s' } },
  summaryTrendStats: ['avg', 'med', 'p(95)', 'p(99)', 'max'],
};

export default function () {
  const index = exec.scenario.iterationInTest;
  const account = fixture.accounts[index % fixture.accounts.length];
  const stream = fixture.streams[index % fixture.streams.length];
  const params = { timeout: '5s', headers: { Accept: 'application/json', 'X-Request-ID': __ENV.P4_ID + '-' + __VU + '-' + __ITER } };
  let path, body, method = 'GET', check;
  const html = r => /<!doctype html/i.test(r.body || '') && !/(?:partial|status)\\?"\s*:\s*(?:true|\\?"UNAVAILABLE)/.test(r.body || '');
  if (kind === 'edge-static') { path = '/brand/vault-tv-icon-32.png'; check = r => /image\//.test(r.headers['Content-Type'] || '') && r.body?.length > 0; }
  else if (kind === 'ssr-explore') { path = index % 2 ? '/videos' : '/'; check = html; }
  else if (kind === 'ssr-channel' || kind === 'ssr-gradual') {
    if (kind === 'ssr-gradual' && __ITER === 0) sleep((__VU - 1) / load);
    path = '/channels/' + account.handle; check = html;
  }
  else if (kind === 'gateway-channel') { path = '/api/screens/channels/' + account.handle; check = r => r.json()?.meta?.partial === false; }
  else if (kind === 'taxonomy') { path = '/api/taxonomy'; check = r => Array.isArray(r.json()?.categories) && Array.isArray(r.json()?.tags); }
  else if (kind === 'discovery') { path = '/api/discovery/graphql'; method = 'POST'; body = { query: queries[index % 2].query, variables: { limit: 20 } }; check = r => r.json()?.data && !r.json()?.errors?.length; }
  else if (kind === 'channel-profile') { path = index % 2 ? '/api/profile/users/' + account.userId : '/api/channels/by-handle/' + account.handle; check = r => Boolean(r.json()?.userId || r.json()?.channel?.channelId); }
  else if (kind === 'session') { path = '/api/profile/me'; params.headers.Authorization = 'Bearer ' + fixture.accounts[index % 32].accessToken; check = r => Boolean(r.json()?.userId); }
  else if (kind === 'login') {
    if (!csrf) { const r = http.get(base + '/api/identity/csrf'); csrf = r.json(); }
    path = '/api/identity/sessions'; method = 'POST'; body = { login: account.handle, password: fixture.password };
    params.headers[csrf.headerName] = csrf.token; params.headers.Origin = base; check = r => Boolean(r.json()?.userId);
  }
  else if (kind === 'watch-party') { path = '/api/watch-parties/' + fixture.party.partyId; params.headers.Authorization = 'Bearer ' + fixture.accounts[0].accessToken; check = r => r.json()?.partyId === fixture.party.partyId; }
  else if (kind === 'stream') { path = '/api/streams/' + stream.streamId; check = r => r.json()?.availability === 'PLAYABLE'; }
  else if (kind === 'hls-manifest') { path = '/hls/' + stream.sessionId + '/index.m3u8'; check = r => (r.body || '').startsWith('#EXTM3U'); }
  else if (kind === 'replay') { path = '/api/chat/vods/' + fixture.vod.vodId + '/messages?fromMs=0&toMs=' + Math.min(30000, fixture.vod.durationMs) + '&limit=50'; check = r => Array.isArray(r.json()?.items) && r.json()?.vodId === fixture.vod.vodId; }
  else if (kind === 'vod-library') { path = '/api/vods?limit=20'; check = r => Array.isArray(r.json()?.items); }
  else if (kind === 'vod-segment') { path = fixture.vodSegmentPath; params.headers.Range = 'bytes=0-131071'; check = r => Boolean(r.body?.length); }
  else if (kind === 'notifications') { path = index % 2 ? '/api/notifications' : '/api/notifications/preferences'; params.headers.Authorization = 'Bearer ' + fixture.accounts[31].accessToken; check = r => index % 2 ? Array.isArray(r.json()?.items) : typeof r.json()?.emailEnabled === 'boolean' && typeof r.json()?.pushEnabled === 'boolean'; }
  else throw new Error('Unknown HTTP flow');
  if (body) params.headers['Content-Type'] = 'application/json';
  const response = http.request(method, base + path, body ? JSON.stringify(body) : null, params);
  attempts.add(1); latency.add(response.timings.duration);
  (statusCounters[response.status] || statusCounters.other).add(1);
  let ok = false;
  try { ok = [200,206].includes(response.status) && Boolean(check(response)); } catch (_) {}
  if(ok)validLatency.add(response.timings.duration);
  valid.add(ok ? 1 : 0); invalid.add(ok ? 0 : 1); limited.add(response.status === 429 ? 1 : 0);
  if (response.status === 200 && !ok && (response.body || '').includes('UNAVAILABLE')) unavailable.add(1);
  if (closed) sleep(1);
}

export function handleSummary(data) {
  const count = key => data.metrics[key]?.values?.count || 0;
  return { 'k6.json': JSON.stringify({ requests: count('p4_attempts'), statuses:Object.fromEntries(Object.keys(statusCounters).map(s=>[s,count('p4_status_'+s)])),
    control_requests: count('http_reqs') - count('p4_attempts'), valid: count('p4_valid'), invalid: count('p4_invalid'),
    http_429: count('p4_429'), partial: count('p4_partial'), dropped: count('dropped_iterations'),
    mean_ms: data.metrics.p4_latency_ms?.values?.avg, p50_ms: data.metrics.p4_latency_ms?.values?.med,
    p95_ms: data.metrics.p4_latency_ms?.values?.['p(95)'], p99_ms: data.metrics.p4_latency_ms?.values?.['p(99)'],
    p50_valid_ms: data.metrics.p4_valid_latency_ms?.values?.med,
    p95_valid_ms: data.metrics.p4_valid_latency_ms?.values?.['p(95)'],
    p99_valid_ms: data.metrics.p4_valid_latency_ms?.values?.['p(99)'],
    bytes_received: count('data_received'),
    elapsed_ms: data.state.testRunDurationMs }, null, 2) };
}
