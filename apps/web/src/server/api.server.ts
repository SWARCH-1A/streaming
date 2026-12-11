// Server-only (".server"): never bundled for the browser.

import {
  discoveryConfig,
  DiscoveryUnavailable,
  GatewayDiscovery,
  type GatewayTarget,
} from './gatewayDiscovery.server';

/**
 * Loader client. Each call receives the incoming request, so identity is per request: only the session
 * and CSRF cookies are forwarded, and only to the configured trusted upstream (Gateway in P2; Core's
 * public listener until the Gateway is deployed). Never to a URL taken from a form, query or event.
 * With B4 (ADR-036) the screen reads choose a Gateway from the registry, restricted to the
 * deployment allowlist; every other read keeps its fixed upstream.
 */
const FORWARDED_COOKIES = new Set(['stream_session', 'XSRF-TOKEN']);

export class UpstreamError extends Error {
  readonly status: number;
  /** True when no HTTP response arrived (connection, DNS, TLS or timeout). */
  readonly transport: boolean;
  constructor(status: number, transport = false) {
    super(`upstream ${status}`);
    this.status = status;
    this.transport = transport;
  }
}

function upstream(streaming = false): string {
  const base = streaming
    ? (process.env.WEB_STREAMING_UPSTREAM ?? process.env.WEB_API_UPSTREAM)
    : process.env.WEB_API_UPSTREAM;
  if (!base) throw new UpstreamError(503);
  return base.replace(/\/$/, '');
}

function cookies(request: Request): string {
  return (request.headers.get('cookie') ?? '')
    .split(';')
    .map((part) => part.trim())
    .filter((part) => FORWARDED_COOKIES.has(part.slice(0, part.indexOf('='))))
    .join('; ');
}

function requestId(request: Request): string | null {
  const value = request.headers.get('x-request-id');
  return value && /^[A-Za-z0-9_-]{1,128}$/.test(value) ? value : null;
}

export function hasSession(request: Request): boolean {
  return cookies(request).includes('stream_session=');
}

/** Screen loaders use the Gateway aggregate with a fixed upstream or with B4 discovery. */
export function gatewayConfigured(): boolean {
  return Boolean(process.env.WEB_GATEWAY_DISCOVERY_URL || process.env.WEB_GATEWAY_UPSTREAM);
}

/** GET only: loaders read. Commands keep running in the browser against the domain APIs. */
export async function serverGet<T>(request: Request, path: string): Promise<T> {
  if (!path.startsWith('/api/')) throw new Error('Loader paths must target the public API');
  return read<T>(request, path, upstream(), true);
}

/** Public live reads need no identity cookies; keep the configured Streaming origin server-only. */
export async function serverStreamGet<T>(request: Request, path: string): Promise<T> {
  if (!path.startsWith('/api/streams/')) throw new Error('Expected a public Streaming path');
  return read<T>(request, path, upstream(true), false);
}

async function read<T>(
  request: Request,
  path: string,
  base: string,
  identity: boolean,
  signal = AbortSignal.any([AbortSignal.timeout(3000), request.signal]),
): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  const cookie = identity ? cookies(request) : '';
  if (cookie) headers.Cookie = cookie;
  const id = requestId(request);
  if (id) headers['X-Request-ID'] = id;
  let response: Response;
  try {
    response = await fetch(base + path, {
      headers,
      redirect: 'error',
      signal,
    });
  } catch {
    throw new UpstreamError(503, true);
  }
  if (!response.ok) throw new UpstreamError(response.status);
  return (await response.json()) as T;
}

/** Domain VOD reads preserve request-local credentials, including private draft previews. */
export async function serverVodGet<T>(request: Request, path: string): Promise<T> {
  if (!/^\/api\/(?:vods|me\/vods)(?:[/?]|$)/.test(path)) throw new Error('Expected VOD API');
  const base = process.env.WEB_VOD_UPSTREAM;
  if (!base) throw new UpstreamError(503);
  return read<T>(request, path, base.replace(/\/$/, ''), true);
}

export async function serverGatewayGet<T>(request: Request, path: string): Promise<T> {
  if (!path.startsWith('/api/screens/')) throw new Error('Expected screen API');
  if (process.env.WEB_GATEWAY_DISCOVERY_URL) return discoveredGatewayGet<T>(request, path);
  const base = process.env.WEB_GATEWAY_UPSTREAM;
  if (!base) throw new UpstreamError(503);
  return read<T>(request, path, base.replace(/\/$/, ''), true);
}

let discovery: GatewayDiscovery | 'misconfigured' | undefined;

/** One resolver per SSR process, created on first use and shared by every loader. */
function gatewayDiscovery(): GatewayDiscovery | null {
  if (discovery === undefined) {
    try {
      const config = discoveryConfig();
      discovery = config ? new GatewayDiscovery(config) : 'misconfigured';
      if (discovery !== 'misconfigured') discovery.start();
    } catch (error) {
      discovery = 'misconfigured';
      console.error(
        JSON.stringify({
          level: 'error',
          component: 'web',
          event: 'gateway_discovery',
          state: 'misconfigured',
          message: error instanceof Error ? error.message : 'invalid configuration',
        }),
      );
    }
  }
  return discovery === 'misconfigured' ? null : discovery;
}

/** Records which Gateway served each screen read, also when that instance can no longer log. */
async function discoveredGatewayGet<T>(request: Request, path: string): Promise<T> {
  const started = performance.now();
  const signal = AbortSignal.any([AbortSignal.timeout(3000), request.signal]);
  const record = (target: string | null, status: number, state?: string) =>
    console.log(
      JSON.stringify({
        level: status === 200 ? 'info' : 'warn',
        component: 'web',
        event: 'gateway_read',
        time: new Date().toISOString(),
        requestId: requestId(request),
        target,
        status,
        ...(state ? { state } : {}),
        ms: Math.round(performance.now() - started),
      }),
    );
  const resolver = gatewayDiscovery();
  if (!resolver) {
    record(null, 503, 'misconfigured');
    throw new UpstreamError(503);
  }
  let target: GatewayTarget;
  try {
    target = await resolver.select(signal);
  } catch (error) {
    record(null, 503, error instanceof DiscoveryUnavailable ? error.state : 'pending');
    throw new UpstreamError(503);
  }
  try {
    const result = await read<T>(request, path, target.origin, true, signal);
    record(target.host, 200);
    return result;
  } catch (error) {
    record(target.host, error instanceof UpstreamError && !error.transport ? error.status : 0);
    throw error;
  }
}

/** Test seam: forget the per-process resolver so a test can change the environment. */
export function resetGatewayDiscovery(): void {
  if (discovery instanceof GatewayDiscovery) discovery.stop();
  discovery = undefined;
}
