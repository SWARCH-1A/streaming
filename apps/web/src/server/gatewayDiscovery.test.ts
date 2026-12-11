import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  type DiscoveryConfig,
  discoveryConfig,
  DiscoveryUnavailable,
  GatewayDiscovery,
} from './gatewayDiscovery.server';

const TOKEN = '6c1f1f3e-5d7a-4c55-9d2b-2b7f1b6a9e01';
const CONFIG: DiscoveryConfig = {
  registry: 'https://consul:8501',
  service: 'gateway-api',
  token: TOKEN,
  allowed: new Set(['gateway:8097', 'gateway-2:8097']),
  refreshMs: 2000,
  maxStaleMs: 15_000,
  timeoutMs: 1500,
};

function entry(id: string, address: string, port = 8097, status = 'passing') {
  return {
    Node: { Node: 'consul' },
    Service: { ID: id, Service: 'gateway-api', Address: address, Port: port },
    Checks: [
      { CheckID: 'serfHealth', Status: 'passing' },
      { CheckID: `health:${id}`, Status: status },
    ],
  };
}

const BOTH = [entry('gateway-api-gateway', 'gateway'), entry('gateway-api-gateway-2', 'gateway-2')];

function answer(body: unknown, init: ResponseInit = {}) {
  return new Response(typeof body === 'string' ? body : JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
    ...init,
  });
}

function setup(replies: (() => Response | Promise<Response>)[]) {
  let clock = 1_000_000;
  const logs: Record<string, unknown>[] = [];
  const requests: { url: string; init: RequestInit | undefined }[] = [];
  const fetch = vi.fn((url: string, init?: RequestInit) => {
    requests.push({ url, init });
    const next = replies.shift();
    if (!next) throw new Error('unexpected registry request');
    return Promise.resolve(next());
  });
  const discovery = new GatewayDiscovery(CONFIG, {
    fetch: fetch as unknown as typeof globalThis.fetch,
    now: () => clock,
    log: (record) => logs.push(record),
  });
  return {
    discovery,
    fetch,
    logs,
    requests,
    advance: (ms: number) => {
      clock += ms;
    },
  };
}

async function hosts(discovery: GatewayDiscovery, count: number) {
  const selected: string[] = [];
  for (let i = 0; i < count; i++) selected.push((await discovery.select()).host);
  return selected;
}

describe('GatewayDiscovery', () => {
  it('queries only the configured service with its read token and spreads reads', async () => {
    const { discovery, requests } = setup([() => answer(BOTH)]);
    expect(await hosts(discovery, 4)).toEqual(['gateway', 'gateway-2', 'gateway', 'gateway-2']);
    expect(requests).toHaveLength(1);
    expect(requests[0]?.url).toBe('https://consul:8501/v1/health/service/gateway-api?passing=true');
    expect(requests[0]?.init?.redirect).toBe('manual');
    expect(requests[0]?.init?.headers).toMatchObject({ 'X-Consul-Token': TOKEN });
    expect((await discovery.select()).origin).toBe('https://gateway:8097');
  });

  it('adds and withdraws eligible instances without a restart', async () => {
    const only = [entry('gateway-api-gateway', 'gateway')];
    const { discovery, logs } = setup([() => answer(only), () => answer(BOTH), () => answer(only)]);
    expect(await hosts(discovery, 2)).toEqual(['gateway', 'gateway']);
    await discovery.refresh();
    expect(new Set(await hosts(discovery, 2))).toEqual(new Set(['gateway', 'gateway-2']));
    await discovery.refresh();
    expect(await hosts(discovery, 3)).toEqual(['gateway', 'gateway', 'gateway']);
    expect(logs.map((log) => log.targets)).toEqual([
      ['gateway'],
      ['gateway', 'gateway-2'],
      ['gateway'],
    ]);
  });

  it('treats a valid answer with zero healthy instances as unavailable at once', async () => {
    const { discovery, logs } = setup([() => answer(BOTH), () => answer([])]);
    await discovery.select();
    await discovery.refresh();
    expect(discovery.state()).toBe('empty');
    await expect(discovery.select()).rejects.toBeInstanceOf(DiscoveryUnavailable);
    await expect(discovery.select()).rejects.toMatchObject({ state: 'empty' });
    expect(logs.at(-1)).toMatchObject({ state: 'empty', targets: [] });
  });

  it('keeps the last valid list while the registry is unreachable, until it expires', async () => {
    const down = () =>
      Promise.reject(new TypeError('fetch failed', { cause: { code: 'ENOTFOUND' } }));
    const { discovery, advance, logs } = setup([() => answer(BOTH), down, down]);
    await discovery.select();
    advance(2000);
    await discovery.refresh();
    expect(discovery.state()).toBe('stale');
    expect(await hosts(discovery, 2)).toEqual(['gateway-2', 'gateway']);
    advance(13_000);
    await discovery.refresh();
    expect(discovery.state()).toBe('expired');
    await expect(discovery.select()).rejects.toMatchObject({ state: 'expired' });
    expect(logs.map((log) => [log.state, log.reason])).toEqual([
      ['available', undefined],
      ['stale', 'unreachable'],
      ['expired', 'unreachable'],
    ]);
  });

  it('recovers the list when the registry answers again', async () => {
    const down = () => Promise.reject(new TypeError('fetch failed'));
    const { discovery, advance } = setup([() => answer(BOTH), down, () => answer(BOTH)]);
    await discovery.refresh();
    advance(16_000);
    await discovery.refresh();
    expect(discovery.state()).toBe('expired');
    await discovery.refresh();
    expect(discovery.state()).toBe('available');
    expect((await discovery.select()).host).toBe('gateway');
  });

  it.each([
    ['unavailable', () => answer('', { status: 500 })],
    ['timeout', () => Promise.reject(new DOMException('timed out', 'TimeoutError'))],
  ])('keeps the verified list after a transient %s rejection', async (reason, failure) => {
    const { discovery, logs } = setup([() => answer(BOTH), failure]);
    await discovery.refresh();
    await discovery.refresh();
    expect(discovery.state()).toBe('stale');
    expect(logs.at(-1)).toMatchObject({ state: 'stale', reason });
  });

  it.each([
    ['credential', () => answer({ error: 'ACL not found' }, { status: 403 })],
    ['credential', () => answer('', { status: 401 })],
    [
      'acl-filtered',
      () => answer([], { headers: { 'X-Consul-Results-Filtered-By-ACLs': 'true' } }),
    ],
    ['status', () => answer('', { status: 307 })],
    [
      'tls',
      () =>
        Promise.reject(
          new TypeError('fetch failed', { cause: { code: 'ERR_TLS_CERT_ALTNAME_INVALID' } }),
        ),
    ],
    [
      'tls',
      () =>
        Promise.reject(
          new TypeError('fetch failed', { cause: { code: 'UNABLE_TO_VERIFY_LEAF_SIGNATURE' } }),
        ),
    ],
  ])('revokes the verified list on %s and keeps the token out of logs', async (reason, failure) => {
    const down = () => Promise.reject(new TypeError('fetch failed'));
    const { discovery, logs } = setup([() => answer(BOTH), failure, down, () => answer(BOTH)]);
    await discovery.refresh();
    await discovery.refresh();
    expect(discovery.state()).toBe('rejected');
    expect(discovery.targets()).toEqual([]);
    expect(logs.at(-1)).toMatchObject({ state: 'rejected', reason });
    // An outage after a bad response cannot restore the discarded list.
    await expect(discovery.select()).rejects.toMatchObject({ state: 'rejected' });
    await discovery.refresh();
    await expect(discovery.select()).rejects.toBeInstanceOf(DiscoveryUnavailable);
    expect(discovery.targets()).toEqual([]);
    await discovery.refresh();
    expect((await discovery.select()).host).toBe('gateway');
    expect(JSON.stringify(logs)).not.toContain(TOKEN);
  });

  it.each([
    ['an address outside the allowlist', [...BOTH, entry('evil', 'attacker.example')]],
    ['an eligible host on another port', [...BOTH, entry('other', 'gateway', 8443)]],
    [
      'another service name',
      [
        {
          ...entry('x', 'gateway'),
          Service: { ID: 'x', Service: 'core', Address: 'gateway', Port: 8097 },
        },
      ],
    ],
    ['a failing check', [...BOTH, entry('third', 'gateway', 8097, 'critical')]],
    ['an empty check list', [{ ...BOTH[0], Checks: [] }]],
    ['only node health', [{ ...BOTH[0], Checks: [{ CheckID: 'serfHealth', Status: 'passing' }] }]],
    ['a missing address', [entry('gateway-api-gateway', '')]],
    ['a non-array payload', { gateway: 'https://gateway:8097' }],
    ['malformed JSON', '[{'],
  ])('rejects the whole answer when it contains %s', async (_, body) => {
    const { discovery, logs } = setup([() => answer(BOTH), () => answer(body)]);
    await discovery.refresh();
    await discovery.refresh();
    expect(discovery.targets()).toEqual([]);
    expect(logs.at(-1)).toMatchObject({ state: 'rejected', reason: 'invalid' });
  });

  it('runs a single registry query at a time', async () => {
    let release: ((response: Response) => void) | undefined;
    const pending = new Promise<Response>((resolve) => {
      release = resolve;
    });
    const { discovery, fetch } = setup([() => pending]);
    const reads = Promise.all([discovery.select(), discovery.select(), discovery.refresh()]);
    expect(fetch).toHaveBeenCalledTimes(1);
    release?.(answer(BOTH));
    const [first, second] = await reads;
    expect([first?.host, second?.host]).toEqual(['gateway', 'gateway-2']);
  });

  it('lets the caller cancel the first wait without leaving the registry query running twice', async () => {
    let release: ((response: Response) => void) | undefined;
    const { discovery, fetch } = setup([
      () =>
        new Promise<Response>((resolve) => {
          release = resolve;
        }),
    ]);
    const controller = new AbortController();
    const read = discovery.select(controller.signal);
    controller.abort();
    await expect(read).rejects.toMatchObject({ state: 'pending' });
    release?.(answer(BOTH));
    await vi.waitFor(() => expect(discovery.state()).toBe('available'));
    expect(fetch).toHaveBeenCalledTimes(1);
    expect((await discovery.select()).host).toBe('gateway');
  });
});

describe('discoveryConfig', () => {
  let directory: string;
  let tokenFile: string;
  const base = () => ({
    WEB_GATEWAY_DISCOVERY_URL: 'https://consul:8501',
    WEB_GATEWAY_DISCOVERY_SERVICE: 'gateway-api',
    WEB_GATEWAY_DISCOVERY_TOKEN_FILE: tokenFile,
    WEB_GATEWAY_DISCOVERY_TARGETS: 'gateway:8097, gateway-2:8097',
  });

  beforeEach(() => {
    directory = mkdtempSync(join(tmpdir(), 'b4-discovery-'));
    tokenFile = join(directory, 'token');
    writeFileSync(tokenFile, `${TOKEN}\n`);
  });
  afterEach(() => rmSync(directory, { recursive: true, force: true }));

  it('is disabled without a registry and keeps the fixed upstream mode', () => {
    expect(discoveryConfig({})).toBeNull();
  });

  it('reads the token from its file and the allowlist from the deployment', () => {
    expect(discoveryConfig(base())).toEqual({
      ...CONFIG,
      allowed: new Set(['gateway:8097', 'gateway-2:8097']),
    });
  });

  it.each([
    ['plain HTTP', { WEB_GATEWAY_DISCOVERY_URL: 'http://consul:8500' }],
    ['credentials in the URL', { WEB_GATEWAY_DISCOVERY_URL: 'https://u:p@consul:8501' }],
    ['a path', { WEB_GATEWAY_DISCOVERY_URL: 'https://consul:8501/v1' }],
    ['an invalid service', { WEB_GATEWAY_DISCOVERY_SERVICE: 'gateway api' }],
    ['an empty allowlist', { WEB_GATEWAY_DISCOVERY_TARGETS: '' }],
    ['a target without port', { WEB_GATEWAY_DISCOVERY_TARGETS: 'gateway' }],
    ['a URL as target', { WEB_GATEWAY_DISCOVERY_TARGETS: 'https://gateway:8097' }],
    ['an interval out of range', { WEB_GATEWAY_DISCOVERY_MAX_STALE_MS: '10' }],
  ])('fails closed with %s', (_, override) => {
    expect(() => discoveryConfig({ ...base(), ...override })).toThrow();
  });

  it('never echoes an invalid token', () => {
    writeFileSync(tokenFile, 'not a token value!');
    expect(() => discoveryConfig(base())).toThrow(/^Discovery token file is invalid$/);
  });
});
