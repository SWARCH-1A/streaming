import http from 'k6/http';
import { Counter } from 'k6/metrics';

const completas = new Counter('a1_completas');
const parciales = new Counter('a1_parciales');
const invalidas = new Counter('a1_invalidas');
const limiteExterno = new Counter('a1_429_externo');

export const options = {
  insecureSkipTLSVerify: false,
  maxRedirects: 0,
  scenarios: {
    explorar: {
      executor: 'constant-arrival-rate', rate: Number(__ENV.A1_TASA || 8),
      timeUnit: '1s', duration: (__ENV.A1_SEGUNDOS || 60) + 's',
      preAllocatedVUs: 24, maxVUs: 48, gracefulStop: '6s',
    },
  },
  summaryTrendStats: ['avg', 'p(95)'],
};

export default function () {
  const id = __ENV.A1_ID + '-' + __VU + '-' + __ITER;
  const res = http.get(__ENV.A1_ORIGEN + '/api/screens/explore', {
    timeout: '5s', headers: { Accept: 'application/json', 'X-Request-ID': id },
  });
  if (res.status === 429) limiteExterno.add(1);
  if (res.status === 200) {
    let data;
    try { data = res.json(); }
    catch (_) { invalidas.add(1); return; }
    const vodValido = ['AVAILABLE', 'EMPTY'].includes(data?.vods?.status)
      && Array.isArray(data.vods?.data?.items);
    if (data?.meta?.requestId === id && data.meta.partial === true) {
      const discovery = data.discovery?.status === 'UNAVAILABLE';
      const vod = data.vods?.status === 'UNAVAILABLE';
      const seccion = discovery && vod ? 'ambos'
        : discovery && vodValido ? 'discovery' : vod ? 'vod' : 'otra';
      parciales.add(1);
      console.log('A1_PARTIAL ' + id + ' ' + seccion);
      return;
    }
    if (data?.meta?.requestId === id && data.meta.partial === false && vodValido
        && data.discovery?.status === 'AVAILABLE'
        && Array.isArray(data.discovery.data?.streams?.items)) {
      completas.add(1);
      return;
    }
  }
  invalidas.add(1);
}

export function handleSummary(data) {
  const count = name => data.metrics[name]?.values?.count ?? 0;
  const result = {
    solicitudes: count('http_reqs'),
    completas: count('a1_completas'),
    parciales: count('a1_parciales'),
    invalidas: count('a1_invalidas'),
    http_429_externo: count('a1_429_externo'),
    descartadas: count('dropped_iterations'),
    p95_ms: data.metrics.http_req_duration?.values?.['p(95)'] ?? null,
    mean_ms: data.metrics.http_req_duration?.values?.avg ?? null,
  };
  return { [__ENV.A1_RESULTADO]: JSON.stringify(result, null, 2) + '\n' };
}
