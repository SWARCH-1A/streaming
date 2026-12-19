import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { afterEach, beforeEach, describe, expect, it, type MockInstance, vi } from 'vitest';

import {
  gatewayConfigured,
  resetGatewayDiscovery,
  serverGatewayGet,
  UpstreamError,
} from './api.server';

const TOKEN = '0f8d2c4e-1b3a-4d5e-8f70-9a1b2c3d4e5f';
const COOKIE = 'stream_session=s1; tracking=t1; XSRF-TOKEN=x1';

function healthy(...hosts: string[]) {
  return hosts.map((host) => ({
    Service: { ID: `gateway-api-${host}`, Service: 'gateway-api', Address: host, Port: 8097 },
    Checks: [{ CheckID: `health:gateway-api-${host}`, Status: 'passing' }],
  }));
}

function page(requestId = 'page-1') {
  return new Request('https://localhost:3445/', {
    headers: { cookie: COOKIE, 'x-request-id': requestId },
  });
}

describe('serverGatewayGet', () => {
  let directory: string;
  let calls: { url: string; headers: Record<string, string> }[];
  let registry: unknown[];
  let log: MockInstance<typeof console.log>;

  beforeEach(() => {
    directory = mkdtempSync(join(tmpdir(), 'b4-api-'));
    writeFileSync(join(directory, 'token'), TOKEN);
    calls = [];
    registry = healthy('gateway', 'gateway-2');
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, init: RequestInit) => {
        const headers = init.headers as Record<string, string>;
        calls.push({ url, headers });
        const body = url.startsWith('https://consul:8501/')
          ? registry
          : { meta: { partial: false } };
        return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
      }),
    );
    log = vi.spyOn(console, 'log').mockImplementation(() => undefined);
  });

  afterEach(() => {
    resetGatewayDiscovery();
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    rmSync(directory, { recursive: true, force: true });
  });

  function discoveryEnv() {
    vi.stubEnv('WEB_GATEWAY_UPSTREAM', '');
    vi.stubEnv('WEB_GATEWAY_DISCOVERY_URL', 'https://consul:8501');
    vi.stubEnv('WEB_GATEWAY_DISCOVERY_SERVICE', 'gateway-api');
    vi.stubEnv('WEB_GATEWAY_DISCOVERY_TOKEN_FILE', join(directory, 'token'));
    vi.stubEnv('WEB_GATEWAY_DISCOVERY_TARGETS', 'gateway:8097,gateway-2:8097');
  }

  it('keeps the fixed upstream when B4 is disabled', async () => {
    vi.stubEnv('WEB_GATEWAY_UPSTREAM', 'https://gateway-api:8097/');
    vi.stubEnv('WEB_GATEWAY_DISCOVERY_URL', '');
    expect(gatewayConfigured()).toBe(true);
    await serverGatewayGet(page(), '/api/screens/explore');
    expect(calls.map((call) => call.url)).toEqual(['https://gateway-api:8097/api/screens/explore']);
    expect(calls[0]?.headers.Cookie).toBe('stream_session=s1; XSRF-TOKEN=x1');
  });

  it('sends each screen read to a discovered, allowlisted Gateway with the filtered cookies', async () => {
    discoveryEnv();
    expect(gatewayConfigured()).toBe(true);
    await serverGatewayGet(page('page-1'), '/api/screens/explore');
    await serverGatewayGet(page('page-2'), '/api/screens/explore?q=b4');
    const reads = calls.filter((call) => !call.url.startsWith('https://consul:8501/'));
    expect(reads.map((call) => call.url)).toEqual([
      'https://gateway:8097/api/screens/explore',
      'https://gateway-2:8097/api/screens/explore?q=b4',
    ]);
    expect(reads.every((call) => call.headers.Cookie === 'stream_session=s1; XSRF-TOKEN=x1')).toBe(
      true,
    );
    const registryCall = calls.find((call) => call.url.startsWith('https://consul:8501/'));
    expect(registryCall?.headers.Cookie).toBeUndefined();
    const records = log.mock.calls
      .map(([line]) => JSON.parse(String(line)) as Record<string, unknown>)
      .filter((record) => record.event === 'gateway_read');
    expect(records).toMatchObject([
      { requestId: 'page-1', target: 'gateway', status: 200 },
      { requestId: 'page-2', target: 'gateway-2', status: 200 },
    ]);
  });

  it('answers 503 without contacting any Gateway when no instance is healthy', async () => {
    discoveryEnv();
    registry = [];
    await expect(serverGatewayGet(page(), '/api/screens/explore')).rejects.toEqual(
      new UpstreamError(503),
    );
    expect(calls.every((call) => call.url.startsWith('https://consul:8501/'))).toBe(true);
  });

  it('starts the 3 s budget before waiting for discovery and reuses it for the Gateway read', async () => {
    discoveryEnv();
    const timeout = vi.spyOn(AbortSignal, 'timeout');
    await serverGatewayGet(page(), '/api/screens/explore');
    expect(timeout.mock.calls).toEqual([[3000], [1500]]);
  });

  it('never forwards credentials to a registry entry outside the allowlist', async () => {
    discoveryEnv();
    registry = healthy('attacker');
    await expect(serverGatewayGet(page(), '/api/screens/explore')).rejects.toBeInstanceOf(
      UpstreamError,
    );
    expect(calls.filter((call) => call.headers.Cookie)).toEqual([]);
  });

  it('fails closed when the discovery configuration is invalid', async () => {
    discoveryEnv();
    vi.stubEnv('WEB_GATEWAY_DISCOVERY_URL', 'http://consul:8500');
    const error = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    await expect(serverGatewayGet(page(), '/api/screens/explore')).rejects.toBeInstanceOf(
      UpstreamError,
    );
    expect(calls).toEqual([]);
    expect(String(error.mock.calls[0]?.[0])).toContain('misconfigured');
  });
});
