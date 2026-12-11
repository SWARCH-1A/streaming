// Server-only (".server"): Service Discovery of the private Gateway group (ADR-036).
import { readFileSync } from 'node:fs';

/**
 * Web SSR asks the Consul registry which Gateway instances pass their health check. A registry
 * entry is only a candidate: it must match the deployment allowlist (host and port). The request
 * URL is rebuilt from that allowlist entry, so TLS verifies the expected name before any cookie
 * leaves this process. The registry can add or withdraw eligible instances, never introduce one.
 */
export interface DiscoveryConfig {
  readonly registry: string;
  readonly service: string;
  readonly token: string;
  readonly allowed: ReadonlySet<string>;
  readonly refreshMs: number;
  readonly maxStaleMs: number;
  readonly timeoutMs: number;
}

export interface GatewayTarget {
  readonly id: string;
  readonly host: string;
  readonly port: number;
  readonly origin: string;
}

/** `available`: fresh list. `stale`: last list after a failed refresh, still within its validity. */
export type DiscoveryState = 'pending' | 'available' | 'stale' | 'empty' | 'expired' | 'rejected';
export type DiscoveryRejection =
  | 'unreachable'
  | 'timeout'
  | 'unavailable'
  | 'tls'
  | 'credential'
  | 'acl-filtered'
  | 'status'
  | 'invalid';

export class DiscoveryUnavailable extends Error {
  readonly state: DiscoveryState;
  constructor(state: DiscoveryState) {
    super(`gateway discovery ${state}`);
    this.state = state;
  }
}

interface Dependencies {
  readonly fetch?: typeof fetch;
  readonly now?: () => number;
  readonly log?: (record: Record<string, unknown>) => void;
}

const MAX_BODY = 256 * 1024;

export class GatewayDiscovery {
  readonly #config: DiscoveryConfig;
  readonly #fetch: typeof fetch;
  readonly #now: () => number;
  readonly #log: (record: Record<string, unknown>) => void;
  #targets: readonly GatewayTarget[] = [];
  #verifiedAt: number | null = null;
  #rejection: DiscoveryRejection | null = null;
  #inflight: Promise<void> | null = null;
  #cursor = 0;
  #timer: ReturnType<typeof setInterval> | null = null;
  #reported = '';

  constructor(config: DiscoveryConfig, dependencies: Dependencies = {}) {
    this.#config = config;
    this.#fetch = dependencies.fetch ?? fetch;
    this.#now = dependencies.now ?? Date.now;
    this.#log = dependencies.log ?? ((record) => console.log(JSON.stringify(record)));
  }

  /** Bounded periodic refresh. The timer never keeps the process alive on shutdown. */
  start(): void {
    if (this.#timer) return;
    this.#timer = setInterval(() => void this.refresh(), this.#config.refreshMs);
    this.#timer.unref();
    void this.refresh();
  }

  stop(): void {
    if (this.#timer) clearInterval(this.#timer);
    this.#timer = null;
  }

  state(): DiscoveryState {
    if (this.#verifiedAt === null)
      return this.#rejection && !isTransient(this.#rejection) ? 'rejected' : 'pending';
    if (this.#targets.length === 0) return 'empty';
    if (this.#now() - this.#verifiedAt >= this.#config.maxStaleMs) return 'expired';
    return this.#rejection ? 'stale' : 'available';
  }

  targets(): readonly GatewayTarget[] {
    return this.#targets;
  }

  /** One registry query in flight per process; concurrent callers share it. */
  refresh(): Promise<void> {
    this.#inflight ??= this.#poll().finally(() => {
      this.#inflight = null;
    });
    return this.#inflight;
  }

  /** Round robin among usable targets. Only the first read of a new process waits for the registry. */
  async select(signal?: AbortSignal): Promise<GatewayTarget> {
    if (this.#verifiedAt === null && !this.#rejection) await this.#firstAnswer(signal);
    const state = this.state();
    if (state !== 'available' && state !== 'stale') {
      this.#report();
      throw new DiscoveryUnavailable(state);
    }
    const target = this.#targets[this.#cursor % this.#targets.length];
    this.#cursor = (this.#cursor + 1) % Number.MAX_SAFE_INTEGER;
    if (!target) throw new DiscoveryUnavailable(state);
    return target;
  }

  async #firstAnswer(signal?: AbortSignal): Promise<void> {
    if (!signal) return this.refresh();
    if (signal.aborted) throw new DiscoveryUnavailable('pending');
    let abort: (() => void) | undefined;
    const aborted = new Promise<never>((_, reject) => {
      abort = () => reject(new DiscoveryUnavailable('pending'));
      signal.addEventListener('abort', abort, { once: true });
    });
    try {
      await Promise.race([this.refresh(), aborted]);
    } finally {
      if (abort) signal.removeEventListener('abort', abort);
    }
  }

  async #poll(): Promise<void> {
    const { registry, service, token, timeoutMs } = this.#config;
    let response: Response;
    let text: string;
    try {
      response = await this.#fetch(
        `${registry}/v1/health/service/${encodeURIComponent(service)}?passing=true`,
        {
          headers: { Accept: 'application/json', 'X-Consul-Token': token },
          redirect: 'manual', // Reject a redirect as an invalid registry response without following it.
          signal: AbortSignal.timeout(timeoutMs),
        },
      );
      if (response.status === 401 || response.status === 403) {
        await response.body?.cancel();
        return this.#reject('credential');
      }
      if (!response.ok) {
        await response.body?.cancel();
        return this.#reject(response.status >= 500 ? 'unavailable' : 'status');
      }
      // Valid token without read scope: Consul answers 200 with the entries filtered out.
      if (response.headers.get('x-consul-results-filtered-by-acls') === 'true') {
        await response.body?.cancel();
        return this.#reject('acl-filtered');
      }
      text = await response.text();
    } catch (error) {
      return this.#reject(classify(error));
    }
    let body: unknown;
    try {
      body = text.length <= MAX_BODY ? JSON.parse(text) : null;
    } catch {
      body = null;
    }
    const targets = this.#parse(body);
    if (!targets) return this.#reject('invalid');
    this.#targets = targets;
    this.#verifiedAt = this.#now();
    this.#rejection = null;
    this.#report();
  }

  /** Any malformed or unauthorized entry invalidates the whole answer. */
  #parse(body: unknown): GatewayTarget[] | null {
    if (!Array.isArray(body)) return null;
    const unique = new Map<string, GatewayTarget>();
    for (const entry of body as unknown[]) {
      if (!isRecord(entry) || !isRecord(entry.Service) || !Array.isArray(entry.Checks)) return null;
      const { ID: id, Service: name, Address: host, Port: port } = entry.Service;
      if (name !== this.#config.service || typeof id !== 'string' || !id) return null;
      if (typeof host !== 'string' || typeof port !== 'number') return null;
      if (!this.#config.allowed.has(`${host}:${port}`)) return null;
      const checks: unknown[] = entry.Checks;
      if (
        !checks.every((check) => isRecord(check) && check.Status === 'passing') ||
        !checks.some((check) => isRecord(check) && check.CheckID === `health:${id}`)
      )
        return null;
      if (!unique.has(`${host}:${port}`))
        unique.set(`${host}:${port}`, { id, host, port, origin: `https://${host}:${port}` });
    }
    return [...unique.values()].sort((a, b) => a.id.localeCompare(b.id));
  }

  #reject(reason: DiscoveryRejection): void {
    this.#rejection = reason;
    if (!isTransient(reason)) {
      this.#targets = [];
      this.#verifiedAt = null;
    }
    this.#report();
  }

  /** Logs transitions only, never the token or the registry payload. */
  #report(): void {
    const state = this.state();
    const targets =
      state === 'available' || state === 'stale' ? this.#targets.map((t) => t.host) : [];
    const reason = this.#rejection;
    const signature = `${state}|${targets.join(',')}|${reason ?? ''}`;
    if (signature === this.#reported) return;
    this.#reported = signature;
    this.#log({
      level: state === 'available' ? 'info' : 'warn',
      component: 'web',
      event: 'gateway_discovery',
      time: new Date(this.#now()).toISOString(),
      service: this.#config.service,
      state,
      targets,
      ...(this.#verifiedAt === null
        ? {}
        : { verifiedAt: new Date(this.#verifiedAt).toISOString() }),
      ...(reason ? { reason } : {}),
    });
  }
}

function isTransient(reason: DiscoveryRejection): boolean {
  return reason === 'timeout' || reason === 'unreachable' || reason === 'unavailable';
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function classify(error: unknown): DiscoveryRejection {
  const name = isRecord(error) && typeof error.name === 'string' ? error.name : '';
  if (name === 'TimeoutError' || name === 'AbortError') return 'timeout';
  const cause = isRecord(error) ? error.cause : undefined;
  const code = isRecord(cause) && typeof cause.code === 'string' ? cause.code : '';
  return /CERT|SSL|TLS|SIGNATURE|SELF_SIGNED|ISSUER|ALTNAME/.test(code) ? 'tls' : 'unreachable';
}

function milliseconds(value: string | undefined, fallback: number, min: number, max: number) {
  if (value === undefined || value === '') return fallback;
  if (!/^\d{1,7}$/.test(value) || Number(value) < min || Number(value) > max)
    throw new Error(`Discovery interval out of range (${min}-${max} ms)`);
  return Number(value);
}

const LABEL = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;

/** Returns null when B4 is disabled. Invalid configuration fails closed; messages carry no secrets. */
export function discoveryConfig(env: NodeJS.ProcessEnv = process.env): DiscoveryConfig | null {
  const registry = env.WEB_GATEWAY_DISCOVERY_URL;
  if (!registry) return null;
  let url: URL;
  try {
    url = new URL(registry);
  } catch {
    throw new Error('WEB_GATEWAY_DISCOVERY_URL must be an HTTPS origin');
  }
  if (
    url.protocol !== 'https:' ||
    url.username ||
    url.password ||
    url.pathname !== '/' ||
    url.search ||
    url.hash
  )
    throw new Error('WEB_GATEWAY_DISCOVERY_URL must be an HTTPS origin');
  const service = env.WEB_GATEWAY_DISCOVERY_SERVICE ?? '';
  if (!LABEL.test(service)) throw new Error('WEB_GATEWAY_DISCOVERY_SERVICE must be a DNS label');
  const file = env.WEB_GATEWAY_DISCOVERY_TOKEN_FILE;
  if (!file) throw new Error('WEB_GATEWAY_DISCOVERY_TOKEN_FILE is required');
  const token = readFileSync(file, 'utf8').trim();
  if (!/^[A-Za-z0-9-]{16,128}$/.test(token)) throw new Error('Discovery token file is invalid');
  const allowed = new Set(
    (env.WEB_GATEWAY_DISCOVERY_TARGETS ?? '')
      .split(',')
      .map((entry) => entry.trim())
      .filter(Boolean),
  );
  for (const entry of allowed) {
    const [host = '', port = '', ...rest] = entry.split(':');
    if (rest.length || !LABEL.test(host) || !/^\d{1,5}$/.test(port) || +port < 1 || +port > 65535)
      throw new Error('WEB_GATEWAY_DISCOVERY_TARGETS must list host:port entries');
  }
  if (!allowed.size) throw new Error('WEB_GATEWAY_DISCOVERY_TARGETS must list host:port entries');
  return {
    registry: url.origin,
    service,
    token,
    allowed,
    refreshMs: milliseconds(env.WEB_GATEWAY_DISCOVERY_REFRESH_MS, 2000, 250, 60_000),
    maxStaleMs: milliseconds(env.WEB_GATEWAY_DISCOVERY_MAX_STALE_MS, 15_000, 1000, 300_000),
    timeoutMs: milliseconds(env.WEB_GATEWAY_DISCOVERY_TIMEOUT_MS, 1500, 100, 10_000),
  };
}
