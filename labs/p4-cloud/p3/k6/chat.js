import http from 'k6/http';
import { WebSocket } from 'k6/websockets';
import { setTimeout } from 'k6/timers';
import { randomBytes } from 'k6/crypto';
import { Counter, Trend } from 'k6/metrics';
import { base, fixture, duration, startAt, login, saveSummary } from './common.js';

const clientFixture = __ENV.CHAT_CLIENT_FIXTURE === 'true';
const senders = clientFixture ? fixture?.accounts : fixture?.accounts?.slice(5, 30);
if (!fixture?.streams?.length || !senders?.length || (!clientFixture && senders.length !== 25))
  throw new Error('Chat requiere cuentas de prueba y al menos una emisión LIVE');
const targetRate = Number(__ENV.CHAT_RATE || 0);
const intervalMs = targetRate ? 1000 * senders.length / targetRate : 1250;
if (!Number.isFinite(intervalMs) || intervalMs < 1000) throw new Error('La frecuencia supera un mensaje por segundo y cuenta');
const observerTarget = Number(__ENV.CHAT_OBSERVERS || 0);
if (observerTarget && (!Number.isInteger(observerTarget) || observerTarget < 1 || observerTarget > 1000 || fixture.streams.length !== 1))
  throw new Error('La medición de lectores simultáneos requiere una sola sala');
const sent = new Counter('chat_sent');
const acks = new Counter('chat_ack');
const delivered = new Counter('chat_delivered');
const ackLatency = new Trend('chat_ack_ms', true);
const deliveryLatency = new Trend('chat_delivery_ms', true);
const missingAck = new Counter('chat_missing_ack');
const missingDelivery = new Counter('chat_missing_delivery');
const duplicates = new Counter('chat_duplicates');
const transport = new Counter('chat_transport_errors');
const late = new Counter('chat_generator_late');
const ready = new Counter('chat_ready');
const readyAtStart = new Counter('chat_ready_at_start');
const observerDeliveries = new Counter('chat_observer_deliveries');
const observerLatency = new Trend('chat_observer_delivery_ms', true);
const observerMissing = new Counter('chat_observer_missing_deliveries');
const roomFirstDelivery = __ENV.CHAT_READINESS === 'true' ? new Trend('chat_room_first_delivery_at_ms', true) : null;
export const options = {
  scenarios: { chat: { executor: 'shared-iterations', vus: 1, iterations: 1, maxDuration: `${duration + 180}s`, gracefulStop: '10s' } },
  noCookiesReset: true,
  setupTimeout: '120s',
  thresholds: {
    chat_sent: ['count>0'], chat_ready: [`count>=${senders.length + fixture.streams.length}`],
    chat_delivery_ms: ['p(95)<1000'], chat_missing_ack: ['count==0'],
    chat_missing_delivery: ['count==0'], chat_duplicates: ['count==0'],
    chat_transport_errors: ['count==0'], chat_generator_late: ['count==0'],
  },
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(90)', 'p(95)', 'p(99)'],
};
if (roomFirstDelivery) {
  for (const stream of fixture.streams) {
    options.thresholds[`chat_room_first_delivery_at_ms{room:${stream.sessionId}}`] = ['min>=0'];
  }
}
if (observerTarget) {
  Object.assign(options.thresholds, {
    chat_ready: [`count>=${senders.length + observerTarget}`],
    chat_ready_at_start: [`count>=${senders.length + observerTarget}`],
    chat_observer_delivery_ms: ['p(95)<1000'],
    chat_observer_missing_deliveries: ['count==0'],
  });
}
function uuid() {
  const bytes = new Uint8Array(randomBytes(16)); bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
  const h = Array.from(bytes, value => value.toString(16).padStart(2, '0')).join('');
  return `${h.slice(0,8)}-${h.slice(8,12)}-${h.slice(12,16)}-${h.slice(16,20)}-${h.slice(20)}`;
}
export function setup() {
  return senders.map(account => login(account, http.cookieJar()));
}
export default function(tokens) {
  for (const metric of [sent, acks, delivered, missingAck, missingDelivery, duplicates, transport, late, ready]) metric.add(0);
  if (observerTarget) for (const metric of [readyAtStart, observerDeliveries, observerMissing]) metric.add(0);
  const sockets = [], pending = new Map(), seenReady = new Set();
  const roomsWithDelivery = new Set();
  const begin = startAt || Date.now() + 2000, end = begin + duration * 1000;
  let finished = false;
  function recordRoomDelivery(record) {
    if (roomFirstDelivery && record.ack && record.delivery && !roomsWithDelivery.has(record.room)) {
      roomsWithDelivery.add(record.room);
      roomFirstDelivery.add(Date.now(), { room: record.room });
    }
  }
  function connect(sid, token, observer, index) {
    function recordTransportError(code) {
      transport.add(1, { code });
      console.warn(`chat ${observer ? 'observer' : 'sender'} ${code} t=${Date.now() - begin}ms`);
    }
    const socket = new WebSocket(`${base.replace(/^https:/, 'wss:')}/realtime/chat/sessions/${sid}`, [], {
      headers: token ? { Origin: base, Cookie: `stream_session=${token}` } : { Origin: base },
      tags: { name: observer ? 'chat_observer' : 'chat_sender', kind: 'chat' },
    });
    sockets.push(socket);
    socket.addEventListener('error', () => { if (!finished) recordTransportError('SOCKET_ERROR'); });
    socket.addEventListener('close', () => { if (!finished && Date.now() < end) recordTransportError('SOCKET_CLOSED'); });
    socket.addEventListener('message', event => {
      let frame;
      try { frame = JSON.parse(event.data); } catch (_) { recordTransportError('INVALID_FRAME'); return; }
      if (frame.type === 'chat.ready' && !seenReady.has(socket)) {
        seenReady.add(socket);
        ready.add(1);
        if (observerTarget && Date.now() < begin) readyAtStart.add(1);
      }
      if (frame.type === 'error') {
        const code = typeof frame.code === 'string' && /^[A-Z0-9_]{1,48}$/.test(frame.code) ? frame.code : 'UNKNOWN_ERROR';
        recordTransportError(code);
        return;
      }
      if (!observer && frame.type === 'message.accepted') {
        const record = pending.get(frame.clientMessageId);
        if (record) {
          if (record.ack) duplicates.add(1);
          else { record.ack = true; acks.add(1); ackLatency.add(Date.now() - record.at); recordRoomDelivery(record); }
        }
      }
      if (observer && frame.type === 'message.created') {
        const record = pending.get(frame.message?.text);
        if (record) {
          if (observerTarget) {
            if (record.readers[index]) { duplicates.add(1); return; }
            record.readers[index] = 1;
            record.readerCount++;
            observerDeliveries.add(1);
            observerLatency.add(Date.now() - record.at);
          } else if (record.delivery) { duplicates.add(1); return; }
          if (!record.delivery) {
            record.delivery = true;
            delivered.add(1);
            deliveryLatency.add(Date.now() - record.at);
            recordRoomDelivery(record);
          }
        }
      }
    });
    if (!observer) {
      function send(sequence) {
        const offset = targetRate ? index * intervalMs / senders.length : index * 50;
        const due = begin + offset + sequence * intervalMs;
        if (due >= end) return;
        setTimeout(() => {
          if (finished) return;
          if (Date.now() - due > 100) late.add(1);
          if (!seenReady.has(socket)) { recordTransportError('SOCKET_NOT_READY'); }
          else {
            const id = uuid();
            const record = { at: Date.now(), ack: false, delivery: false, room: sid };
            if (observerTarget) {
              record.readers = new Uint8Array(observerTarget);
              record.readerCount = 0;
            }
            pending.set(id, record);
            sent.add(1); socket.send(JSON.stringify({ type: 'message.send', clientMessageId: id, text: id }));
          }
          send(sequence + 1);
        }, Math.max(0, due - Date.now()));
      }
      send(0);
    }
  }
  if (observerTarget) {
    for (let index = 0; index < observerTarget; index++) {
      setTimeout(() => { if (!finished) connect(fixture.streams[0].sessionId, null, true, index); }, index * 40);
    }
  } else {
    fixture.streams.forEach((stream, index) => connect(stream.sessionId, null, true, index));
  }
  tokens.forEach((token, index) => connect(fixture.streams[index % fixture.streams.length].sessionId, token, false, index));
  setTimeout(() => {
    finished = true;
    for (const record of pending.values()) {
      if (!record.ack) missingAck.add(1);
      if (!record.delivery) missingDelivery.add(1);
      if (observerTarget && record.readerCount < observerTarget) observerMissing.add(observerTarget - record.readerCount);
    }
    sockets.forEach(socket => socket.close());
  }, Math.max(0, end + 5000 - Date.now()));
}
export const handleSummary = saveSummary;
