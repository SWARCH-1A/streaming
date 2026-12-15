import { firefox } from 'playwright';
import { createRequire } from 'node:module';
import { readFileSync, writeFileSync, existsSync, mkdirSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const require = createRequire(import.meta.url);
const config = JSON.parse(readFileSync(resolve(root, 'config.json')));
const fixture = process.env.VIDEO_TEST_STREAMS
  ? { baseUrl: config.baseUrl.replace(/\/$/, ''), streams: JSON.parse(process.env.VIDEO_TEST_STREAMS) }
  : JSON.parse(readFileSync(resolve(root, config.fixtureFile)));
const output = resolve(process.env.VIDEO_OUTPUT);
const control = resolve(process.env.VIDEO_CONTROL);
const readyFile = resolve(process.env.VIDEO_READY);
const players = Number(process.env.PLAYERS || 5);
const ca = resolve(root, config.caFile);
const origin = config.baseUrl.replace(/\/$/, '');
if (fixture.baseUrl !== origin || !fixture.streams.length || !Number.isInteger(players) || players < 1 || players > 100)
  throw new Error('Configuración de video inválida');
const report = { kind: 'real-browser-video', playersRequested: players, streams: fixture.streams.length, firstFramesMs: [], players: [], failures: [], hlsRequests: 0, hlsBytes: 0, hlsCancelledOnShutdown: 0, httpStatuses: {}, leaseCreates: 0, heartbeats: 0, leaseDeletes: 0, browser: '' };
report.failureCounts = {};
const pause = ms => new Promise(resolve => setTimeout(resolve, Math.max(0, ms)));
let context, begin = Infinity, end = Infinity, stopping = false;
const pages = [];
const playerRuns = [];
function fail(operation, value) {
  report.failureCounts[operation] = (report.failureCounts[operation] || 0) + 1;
  if (report.failures.length < 1000) report.failures.push({ operation, value });
}
function write() { writeFileSync(output, JSON.stringify(report, null, 2), { mode: 0o600 }); }
async function cleanup() {
  if (stopping) return;
  stopping = true;
  const values = await Promise.all(pages.map(page => page.evaluate(async () => window.stopPerfPlayer ? await window.stopPerfPlayer() : null).catch(() => null)));
  report.players = values.flatMap((value, index) => value ? [{ ...value, ...playerRuns[index] }] : []);
  report.thresholdsPass = report.firstFramesMs.length === players && report.firstFramesMs.every(value => value <= 5000) && report.failures.length === 0 && report.players.length === players && report.players.every(value => value.frames > 0 && value.lease && value.maxStallMs <= 5000 && value.maxHeartbeatGapMs <= 15000) && report.leaseDeletes === players;
  write();
  await context?.close().catch(() => {});
}
process.on('SIGTERM', () => { fail('interrupted', 'Ensayo interrumpido'); cleanup().finally(() => process.exit(130)); });
process.on('SIGINT', () => { fail('interrupted', 'Ensayo interrumpido'); cleanup().finally(() => process.exit(130)); });
try {
  const nss = resolve(dirname(output), 'firefox-profile'); mkdirSync(nss, { recursive: true, mode: 0o700 });
  for (const args of [['-N','--empty-password','-d',`sql:${nss}`], ['-A','-n','Vault TV prueba','-t','C,,','-i',ca,'-d',`sql:${nss}`]]) {
    if (spawnSync('certutil', args, { stdio: 'pipe' }).status !== 0) throw new Error('Se requiere certutil (libnss3-tools) para confiar solo en la CA del ensayo');
  }
  context = await firefox.launchPersistentContext(nss, { headless: true, viewport: { width: 640, height: 480 }, firefoxUserPrefs: { 'media.suspend-bkgnd-video.enabled': false } });
  report.browser = context.browser().version();
  for (let index = 0; index < players; index++) {
    const page = await context.newPage(); pages.push(page);
    const player = { firstFrameMs: null, errors: 0, leaseClosed: false };
    playerRuns.push(player);
    const started = new WeakMap();
    page.on('request', request => {
      const path = new URL(request.url()).pathname;
      if (path.startsWith('/hls/') && !path.endsWith('/preview.jpg')) started.set(request, Date.now());
    });
    const measured = request => { const at = started.get(request); return at >= begin && at < end; };
    page.on('response', response => {
      if (!measured(response.request())) return;
      report.hlsRequests++; const status = String(response.status()); report.httpStatuses[status] = (report.httpStatuses[status] || 0) + 1;
      if (!response.ok()) {
        player.errors++;
        fail('hls-http', { status: response.status(), elapsedMs: Date.now() - begin,
          path: new URL(response.url()).pathname });
      }
    });
    page.on('requestfinished', async request => { if (measured(request)) try { report.hlsBytes += (await request.sizes()).responseBodySize; } catch (_) { fail('hls-metrics', 'Sin tamaño de respuesta'); } });
    page.on('requestfailed', request => {
      if (!measured(request)) return;
      const reason = request.failure()?.errorText || 'Sin diagnóstico del navegador';
      const at = Date.now();
      const shutdown = stopping && at >= end;
      if (shutdown && /NS_BINDING_ABORTED|NS_ERROR_ABORT|ERR_ABORTED|CANCELLED|CANCELED/i.test(reason)) {
        report.hlsCancelledOnShutdown++;
        return;
      }
      player.errors++;
      fail('hls-network', {
        reason, elapsedMs: at - begin, phase: shutdown ? 'shutdown' : 'playback',
        path: new URL(request.url()).pathname,
      });
    });
    const playerDocument = origin + '/__vault_perf_player__';
    await page.route(playerDocument, route => route.fulfill({
      status: 200, contentType: 'text/html; charset=utf-8',
      body: '<!doctype html><title>Reproducción de prueba</title><video id="perf-video" muted playsinline width="640" height="360"></video>',
    }));
    await page.goto(playerDocument, { waitUntil: 'domcontentloaded', timeout: 20000 });
    await page.exposeFunction('perfMetric', (name, value) => {
      if (name === 'first') { player.firstFrameMs = value; report.firstFramesMs.push(value); }
      else if (name === 'fail') { player.errors++; fail(value.operation, value.status); }
      else {
        if (name === 'leaseDeletes') player.leaseClosed = true;
        report[name]++;
      }
    });
    await page.addScriptTag({ path: require.resolve('hls.js/dist/hls.min.js') });
  }
  writeFileSync(readyFile, JSON.stringify({ ready: true, browser: report.browser }), { mode: 0o600 });
  const deadline = Date.now() + 180000;
  while (!existsSync(control)) { if (Date.now() > deadline) throw new Error('No llegó la señal de inicio'); await pause(100); }
  const schedule = JSON.parse(readFileSync(control)); begin = schedule.startAtMs; end = begin + schedule.seconds * 1000;
  report.durationSeconds = schedule.seconds; report.startAtUtc = new Date(begin).toISOString(); report.rampSeconds = Math.floor((players - 1) / 5) * 3;
  for (let index = 0; index < players; index++) {
    await pause(begin + Math.floor(index / 5) * 3000 - Date.now());
    await pages[index].evaluate(({ sid, origin }) => {
      const video = document.querySelector('#perf-video'); const start = performance.now();
      let first = false, lease, timer, active = true, lastBeat, maxGap = 0, lastTime = 0, progress = performance.now(), stall = 0;
      const metric = (name, value) => window.perfMetric(name, value);
      const call = async (path, options) => {
        try { const response = await fetch(origin + path, { ...options, signal: AbortSignal.timeout(5000) }); if (!response.ok) { metric('fail', { operation: 'lease', status: response.status }); return null; } return response; }
        catch (_) { metric('fail', { operation: 'lease', status: 'network/deadline' }); return null; }
      };
      const progressTimer = setInterval(() => {
        if (video.currentTime > lastTime) { lastTime = video.currentTime; progress = performance.now(); }
        else if (first) stall = Math.max(stall, performance.now() - progress);
      }, 1000);
      const firstTimer = setTimeout(() => { if (!first) metric('fail', { operation: 'first-frame', status: 'deadline-5s' }); }, 5000);
      video.requestVideoFrameCallback(async () => {
        first = true; clearTimeout(firstTimer); metric('first', performance.now() - start);
        const response = await call(`/api/streams/sessions/${sid}/viewer-leases`, { method: 'POST', headers: { 'Idempotency-Key': crypto.randomUUID() } });
        if (!response) return;
        lease = await response.json(); metric('leaseCreates'); lastBeat = performance.now();
        const beat = async () => {
          if (!active) return;
          if (await call(`/api/streams/viewer-leases/${lease.leaseId}/heartbeat`, { method: 'PUT', headers: { Authorization: `ViewerLease ${lease.leaseToken}` } })) {
            const now = performance.now(); maxGap = Math.max(maxGap, now - lastBeat); lastBeat = now; metric('heartbeats');
          }
          if (active) timer = setTimeout(beat, 10000);
        };
        timer = setTimeout(beat, 10000);
      });
      const hls = new window.Hls({ enableWorker: true, backBufferLength: 10 });
      hls.on(window.Hls.Events.ERROR, (_event, data) => { if (data.fatal) metric('fail', { operation: 'hls-player', status: data.type }); });
      hls.loadSource(`${origin}/hls/${sid}/index.m3u8`); hls.attachMedia(video); video.play().catch(() => metric('fail', { operation: 'play', status: 'autoplay' }));
      window.stopPerfPlayer = async () => {
        const quality = video.getVideoPlaybackQuality();
        active = false; clearTimeout(timer); clearTimeout(firstTimer); clearInterval(progressTimer); hls.destroy(); video.pause();
        if (lastBeat) maxGap = Math.max(maxGap, performance.now() - lastBeat);
        if (lease && await call(`/api/streams/viewer-leases/${lease.leaseId}`, { method: 'DELETE', headers: { Authorization: `ViewerLease ${lease.leaseToken}` } })) metric('leaseDeletes');
        return { frames: quality.totalVideoFrames, droppedFrames: quality.droppedVideoFrames, lease: !!lease, maxStallMs: stall, maxHeartbeatGapMs: maxGap };
      };
    }, { sid: fixture.streams[index % fixture.streams.length].sessionId, origin });
  }
  await pause(end + 5000 - Date.now());
} catch (error) {
  console.error('Video:', error.message); fail('driver', error.message);
} finally {
  await cleanup();
}
process.exitCode = report.thresholdsPass ? 0 : 1;
