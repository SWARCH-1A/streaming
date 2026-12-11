import http from 'k6/http';
import { check, sleep } from 'k6';
import { Counter } from 'k6/metrics';

const expected = JSON.parse(open(__ENV.A2_FIXTURE));
const valid = new Counter('catalog_valid');
const httpErrors = new Counter('catalog_http_errors');
const contentErrors = new Counter('catalog_content_errors');
const limited = new Counter('catalog_429');
const cold = __ENV.A2_MODE === 'cold';

export const options = {
  insecureSkipTLSVerify: false,
  maxRedirects: 0,
  scenarios: {
    catalog: cold
      ? { executor: 'shared-iterations', vus: 1, iterations: 1, maxDuration: '10s' }
      : {
          executor: 'constant-vus',
          vus: Number(__ENV.A2_VUS),
          duration: __ENV.A2_SECONDS + 's',
          gracefulStop: '6s',
        },
  },
  summaryTrendStats: ['avg', 'p(95)'],
};

function sameList(actual, wanted) {
  return Array.isArray(actual) && actual.length === wanted.length
    && actual.every((item, index) => item && Object.keys(item).length === 3
      && item.id === wanted[index].id && item.name === wanted[index].name && item.active === true);
}

function sameCatalog(response) {
  const directives = (response.headers['Cache-Control'] || '').toLowerCase().split(',').map(s => s.trim());
  if (response.status !== 200 || !directives.includes('no-cache')
      || !/^application\/json(?:\s*;|$)/i.test(response.headers['Content-Type'] || '')) return false;
  try {
    const body = response.json();
    return body && Object.keys(body).length === 3 && body.catalogVersion === expected.catalogVersion
      && sameList(body.categories, expected.categories) && sameList(body.tags, expected.tags);
  } catch (_) {
    return false;
  }
}

export default function () {
  const response = http.get(__ENV.A2_ORIGIN + '/api/taxonomy', {
    headers: { Accept: 'application/json', 'X-Request-ID': __ENV.A2_CASE + '-' + __VU + '-' + __ITER },
    tags: { name: 'Catalog' },
    timeout: '5s',
  });
  const ok = check(response, { 'Catálogo con versión, contenido y orden esperados': sameCatalog });
  valid.add(ok ? 1 : 0);
  httpErrors.add(response.status === 200 ? 0 : 1);
  contentErrors.add(response.status === 200 && !ok ? 1 : 0);
  limited.add(response.status === 429 ? 1 : 0);
  if (!cold) sleep(Number(__ENV.A2_PAUSE_MS) / 1000);
}

export function handleSummary(data) {
  const count = name => data.metrics[name] ? data.metrics[name].values.count : 0;
  const timings = data.metrics.http_req_duration?.values || {};
  return {
    'k6.json': JSON.stringify({
      requests: count('http_reqs'),
      valid: count('catalog_valid'),
      http_errors: count('catalog_http_errors'),
      content_errors: count('catalog_content_errors'),
      http_429: count('catalog_429'),
      mean_ms: timings.avg ?? null,
      p95_ms: timings['p(95)'] ?? null,
      elapsed_ms: data.state.testRunDurationMs,
    }, null, 2) + '\n',
  };
}
