import http from 'k6/http';
import { sleep } from 'k6';
import { Trend, Rate, Counter } from 'k6/metrics';

export const base = (__ENV.BASE_URL || '').replace(/\/$/, '');
if (!/^https:\/\//.test(base)) throw new Error('BASE_URL debe usar HTTPS');
export const fixture = __ENV.FIXTURE ? JSON.parse(open(__ENV.FIXTURE)) : null;
export const queries = JSON.parse(open('../data/graphql-queries.json'));
export const duration = Number(__ENV.DURATION_SECONDS || 600);
export const startAt = Number(__ENV.START_AT_MS || 0);
export const profile = __ENV.PROFILE || 'nominal';
export const latency = new Trend('api_latency_ms', true);
export const errors = new Rate('api_errors');
export const attempts = new Counter('api_requests');
export const limited = new Counter('api_429');
export const invalid = new Counter('functional_errors');
const statusCounters = {};
for (const status of [0,200,201,204,400,401,403,404,408,409,410,413,422,429,500,502,503,504,'other']) statusCounters[status] = new Counter(`api_status_${status}`);

export function json(response) { try { return response.json(); } catch (_) { return null; } }
export function waitStart() { if (Date.now() < startAt) sleep((startAt - Date.now()) / 1000); }
export function control(path, method = 'GET', body = null, extra = {}) {
  return http.request(method, base + path, body === null ? null : JSON.stringify(body), {
    headers: { Origin: base, 'Content-Type': 'application/json', ...extra },
    tags: { name: path, kind: 'control' }, timeout: '10s', redirects: 0,
  });
}
export function login(account, jar = http.cookieJar()) {
  const tokenResponse = control('/api/identity/csrf');
  const csrf = json(tokenResponse);
  if (tokenResponse.status !== 200 || !csrf?.headerName || !csrf?.token) throw new Error('No se obtuvo CSRF válido');
  const response = control('/api/identity/sessions', 'POST', {
    login: account.handle, password: fixture.password,
  }, { [csrf.headerName]: csrf.token });
  if (response.status !== 200) throw new Error(`Login de fixture rechazado: HTTP ${response.status}`);
  const values = jar.cookiesForURL(base).stream_session;
  if (!values?.length) throw new Error('Login sin cookie de sesión');
  return values[0];
}
export function measured(name, method, path, body = null, extra = {}, validate = () => true) {
  const stage = profile === 'stress' ? String(Math.min(3, Math.floor((Date.now() - (startAt || globalThis.__perfStart || Date.now())) / (duration * 1000 / 4)))) : 'nominal';
  const tags = { endpoint: name, stage, kind: 'measured', name };
  const response = http.request(method, base + path, body === null ? null : JSON.stringify(body), {
    headers: { Origin: base, 'Content-Type': 'application/json', ...extra },
    tags, timeout: '5s', redirects: 0,
  });
  let valid = false;
  try { valid = response.status >= 200 && response.status < 300 && validate(json(response)); } catch (_) { /* invalid response */ }
  attempts.add(1, tags); errors.add(!valid, tags);
  (statusCounters[response.status] || statusCounters.other).add(1);
  latency.add(response.timings.duration, tags);
  if (response.status === 429) limited.add(1, tags);
  if (response.status >= 200 && response.status < 300 && !valid) invalid.add(1, tags);
  return response;
}
export function saveSummary(data) {
  return { [__ENV.SUMMARY_PATH || '/dev/stdout']: JSON.stringify(data, null, 2) };
}
