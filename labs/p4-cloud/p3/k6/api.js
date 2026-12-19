import http from 'k6/http';
import exec from 'k6/execution';
import { fixture, queries, duration, startAt, profile as runProfile, measured, control, json, saveSummary } from './common.js';

const rates = runProfile === 'smoke'
  ? { taxonomy: 1, discovery: 1, search: 1 }
  : { login: 2, discovery: 3, search: 1, taxonomy: 1, channel: 1, profile: 1, stream: 1 };
if (runProfile !== 'smoke' && (!fixture?.accounts?.length || !fixture?.streams?.length))
  throw new Error('El perfil nominal requiere private/fixture.json generado en el servidor');
const startDelay = `${Math.max(0, Math.round(startAt - Date.now()))}ms`;
const scenarios = {};
const thresholds = { 'dropped_iterations': ['count==0'], functional_errors: ['count==0'] };
for (const [name, rate] of Object.entries(rates)) {
  scenarios[name] = runProfile === 'stress' ? {
    executor: 'ramping-arrival-rate', exec: name, startRate: rate, timeUnit: '1s', startTime: startDelay,
    preAllocatedVUs: Math.max(4, rate * 20), maxVUs: Math.max(4, rate * 20),
    stages: [1, 2, 4, 8].map(multiplier => ({ duration: `${duration / 4}s`, target: rate * multiplier })),
    gracefulStop: '10s',
  } : {
    executor: 'constant-arrival-rate', exec: name, rate, timeUnit: '1s', duration: `${duration}s`, startTime: startDelay,
    preAllocatedVUs: Math.max(4, rate * 3), maxVUs: Math.max(4, rate * 6), gracefulStop: '10s',
  };
  thresholds[`api_latency_ms{endpoint:${name}}`] = ['p(95)<=2000'];
  thresholds[`api_requests{endpoint:${name}}`] = ['count>0'];
  thresholds[`api_errors{endpoint:${name}}`] = [runProfile === 'stress' ? 'rate<=1' : 'rate==0'];
  if (runProfile === 'stress') for (let stage = 0; stage < 4; stage++) {
    thresholds[`api_latency_ms{endpoint:${name},stage:${stage}}`] = ['p(95)>=0'];
    thresholds[`api_errors{endpoint:${name},stage:${stage}}`] = ['rate<=1'];
    thresholds[`api_requests{endpoint:${name},stage:${stage}}`] = ['count>=0'];
  }
}
export const options = {
  scenarios, thresholds, noCookiesReset: true, discardResponseBodies: false,
  systemTags: ['status', 'method', 'name', 'scenario', 'error_code'],
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(90)', 'p(95)', 'p(99)'],
};
let csrf;
export function login() {
  if (!csrf) {
    const response = control('/api/identity/csrf'); csrf = json(response);
    if (response.status !== 200 || !csrf?.token) throw new Error('Falló la preparación CSRF');
  }
  const account = fixture.accounts[exec.scenario.iterationInTest % fixture.accounts.length];
  measured('login', 'POST', '/api/identity/sessions', { login: account.handle, password: fixture.password },
    { [csrf.headerName]: csrf.token }, value => !!value?.userId);
}
function graphql(name, index) {
  measured(name, 'POST', '/api/discovery/graphql', { query: queries[index].query, variables: { limit: 20 } }, {},
    value => !!value?.data && !value.errors?.length);
}
export function discovery() { graphql('discovery', 0); }
export function search() { graphql('search', 1); }
export function taxonomy() { measured('taxonomy', 'GET', '/api/taxonomy', null, {}, value => Array.isArray(value?.categories) && Array.isArray(value?.tags)); }
export function channel() { measured('channel', 'GET', `/api/channels/by-handle/${fixture.accounts[0].handle}`, null, {}, value => !!value?.channel?.channelId); }
export function profile() { measured('profile', 'GET', `/api/profile/users/${fixture.accounts[0].userId}`, null, {}, value => !!value?.userId); }
export function stream() { measured('stream', 'GET', `/api/streams/${fixture.streams[0].streamId}`, null, {}, value => value?.availability === 'PLAYABLE'); }
export const handleSummary = saveSummary;
