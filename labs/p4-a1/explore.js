import http from 'k6/http';
import { check, sleep } from 'k6';
import { Counter } from 'k6/metrics';

const valid = new Counter('explore_valid');
const httpErrors = new Counter('explore_http_errors');
const contentErrors = new Counter('explore_content_errors');
const limited = new Counter('explore_429');
const origin = __ENV.A1_ORIGIN;
const token = __ENV.A1_TOKEN;

export const options = {
  insecureSkipTLSVerify: false,
  maxRedirects: 0,
  scenarios: { explore: {
    executor: 'constant-vus', vus: Number(__ENV.A1_VUS || 1),
    duration: (__ENV.A1_SECONDS || '60') + 's', gracefulStop: '6s',
  } },
  summaryTrendStats: ['avg', 'p(95)'],
};

function complete(response, requestId) {
  if (response.status !== 200) return false;
  try {
    const body = response.json();
    return body.meta.partial === false && body.meta.requestId === requestId
      && body.discovery.status === 'AVAILABLE' && Array.isArray(body.discovery.data.streams.items)
      && ['AVAILABLE', 'EMPTY'].includes(body.vods.status) && Array.isArray(body.vods.data.items);
  } catch (_) {
    return false;
  }
}

export default function () {
  const requestId = token + '-' + __VU + '-' + __ITER;
  const response = http.get(origin + '/api/screens/explore', {
    headers: { Accept: 'application/json', 'X-Request-ID': requestId },
    timeout: '5s', tags: { name: 'Explore' },
  });
  const ok = check(response, { 'Explorar completo y correlacionado': r => complete(r, requestId) });
  valid.add(ok ? 1 : 0);
  httpErrors.add(response.status === 200 ? 0 : 1);
  contentErrors.add(response.status === 200 && !ok ? 1 : 0);
  limited.add(response.status === 429 ? 1 : 0);
  sleep(Number(__ENV.A1_PAUSE_MS || 0) / 1000);
}

export function handleSummary(data) {
  const metrics = data.metrics;
  const count = name => metrics[name] ? metrics[name].values.count : 0;
  const timings = metrics.http_req_duration ? metrics.http_req_duration.values : {};
  const result = {
    requests: count('http_reqs'), valid: count('explore_valid'),
    http_errors: count('explore_http_errors'), content_errors: count('explore_content_errors'),
    http_429: count('explore_429'), mean_ms: timings.avg, p95_ms: timings['p(95)'],
    elapsed_ms: data.state.testRunDurationMs,
  };
  return { 'k6.json': JSON.stringify(result, null, 2) };
}
