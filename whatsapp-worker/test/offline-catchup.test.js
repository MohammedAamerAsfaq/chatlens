'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');

const {
  OfflineCatchUp, BATCH_SIZE, MIN_REQUEST_INTERVAL_MS, STALL_BASE_MS,
  MAX_UNANSWERED_REQUESTS, MAX_REQUESTS_PER_CONNECTION,
} = require('../src/offline-catchup');

// A manual clock: timers only fire when the test advances time.
function makeClock() {
  let now = 0;
  let pending = [];
  return {
    now: () => now,
    timers: {
      setTimeout: (fn, ms) => { const t = { at: now + ms, fn }; pending.push(t); return t; },
      clearTimeout: (t) => { pending = pending.filter(p => p !== t); },
    },
    advance(ms) {
      const until = now + ms;
      for (;;) {
        const due = pending.filter(p => p.at <= until).sort((a, b) => a.at - b.at)[0];
        if (!due) break;
        pending = pending.filter(p => p !== due);
        now = due.at;
        due.fn();
      }
      now = until;
    },
  };
}

function makeCatchUp() {
  const clock = makeClock();
  const requests = [];
  const giveUps = [];
  const logger = { info() {}, warn() {}, error() {} };
  const catchUp = new OfflineCatchUp({
    sessionId: 's1', logger, timers: clock.timers, now: clock.now,
    sendBatchRequest: (count) => { requests.push({ at: clock.now(), count }); },
    onGiveUp: (info) => giveUps.push(info),
  });
  const preview = { tag: 'ib', attrs: {}, content: [{ tag: 'offline_preview', attrs: { count: '450' } }] };
  const offlineStanza = { tag: 'message', attrs: { offline: '1', id: 'x' } };
  const deliver = (n) => { for (let i = 0; i < n; i++) catchUp.onFrame(offlineStanza); };
  return { catchUp, clock, requests, giveUps, preview, deliver };
}

test('asks for the next batch only after the previous one has arrived', async () => {
  const { catchUp, clock, requests, preview, deliver } = makeCatchUp();
  catchUp.start(preview); // Baileys already sent request 1

  deliver(BATCH_SIZE - 1);
  assert.equal(requests.length, 0, 'no request while the batch is still arriving');

  clock.advance(MIN_REQUEST_INTERVAL_MS);
  deliver(1);
  await Promise.resolve();
  assert.equal(requests.length, 1);
  assert.equal(requests[0].count, BATCH_SIZE);

  // Live (non-offline) traffic never counts toward a batch.
  catchUp.onFrame({ tag: 'message', attrs: { id: 'live' } });
  catchUp.onFrame(new Uint8Array([1, 2]));
  assert.equal(catchUp.receivedSinceRequest, 0);
});

test('never sends two requests closer together than the minimum interval', async () => {
  const { catchUp, clock, requests, preview, deliver } = makeCatchUp();
  catchUp.start(preview);
  deliver(BATCH_SIZE); // arrived instantly — must wait out the interval
  await Promise.resolve();
  assert.equal(requests.length, 0);
  clock.advance(MIN_REQUEST_INTERVAL_MS);
  await Promise.resolve();
  assert.equal(requests.length, 1);

  deliver(BATCH_SIZE);
  clock.advance(MIN_REQUEST_INTERVAL_MS);
  await Promise.resolve();
  assert.equal(requests.length, 2);
  assert.ok(requests[1].at - requests[0].at >= MIN_REQUEST_INTERVAL_MS);
});

test('stops for good when WhatsApp says the backlog is done', async () => {
  const { catchUp, clock, requests, preview, deliver } = makeCatchUp();
  catchUp.start(preview);
  deliver(40);
  catchUp.finish({ tag: 'ib', attrs: {}, content: [{ tag: 'offline', attrs: { count: '40' } }] });
  clock.advance(60 * 60 * 1000);
  deliver(BATCH_SIZE);
  await Promise.resolve();
  assert.equal(requests.length, 0);
  catchUp.start(preview); // a stray second preview on the same connection is ignored
  clock.advance(60 * 60 * 1000);
  assert.equal(requests.length, 0);
});

test('a stalled batch gets backed-off fallback requests, then gives up and alerts', async () => {
  const { catchUp, clock, requests, giveUps, preview, deliver } = makeCatchUp();
  catchUp.start(preview);
  deliver(30); // partial batch, then nothing

  clock.advance(STALL_BASE_MS - 1);
  assert.equal(requests.length, 0, 'no fallback before the stall wait');
  clock.advance(1);
  assert.equal(requests.length, 1);

  // Each fallback that brings nothing doubles the wait: 60s, 120s, 240s.
  clock.advance(STALL_BASE_MS * 2);
  clock.advance(STALL_BASE_MS * 4);
  clock.advance(STALL_BASE_MS * 8);
  assert.equal(requests.length, MAX_UNANSWERED_REQUESTS);
  assert.equal(giveUps.length, 0);

  clock.advance(STALL_BASE_MS * 16);
  assert.equal(giveUps.length, 1);
  assert.equal(giveUps[0].reason, 'stalled');
  const gaps = requests.slice(1).map((r, i) => r.at - requests[i].at);
  assert.deepEqual(gaps, [STALL_BASE_MS * 2, STALL_BASE_MS * 4, STALL_BASE_MS * 8]);

  clock.advance(24 * 60 * 60 * 1000);
  deliver(BATCH_SIZE * 3);
  assert.equal(requests.length, MAX_UNANSWERED_REQUESTS, 'nothing more after giving up');
});

test('a stanza arriving resets the fallback backoff', async () => {
  const { catchUp, clock, requests, preview, deliver } = makeCatchUp();
  catchUp.start(preview);
  clock.advance(STALL_BASE_MS); // fallback 1
  clock.advance(STALL_BASE_MS * 2); // fallback 2
  assert.equal(requests.length, 2);
  deliver(1);
  assert.equal(catchUp.unansweredRequests, 0);
  clock.advance(STALL_BASE_MS);
  assert.equal(requests.length, 3, 'back to the base wait');
});

test('caps the number of requests per connection', async () => {
  const { catchUp, clock, requests, giveUps, preview, deliver } = makeCatchUp();
  catchUp.start(preview);
  for (let i = 0; i < MAX_REQUESTS_PER_CONNECTION + 5; i++) {
    deliver(BATCH_SIZE);
    clock.advance(MIN_REQUEST_INTERVAL_MS);
  }
  assert.equal(requests.length, MAX_REQUESTS_PER_CONNECTION - 1, 'Baileys sent the first one');
  assert.equal(giveUps.length, 1);
  assert.equal(giveUps[0].reason, 'capped');
});

test('dispose on connection close cancels any pending request', async () => {
  const { catchUp, clock, requests, preview, deliver } = makeCatchUp();
  catchUp.start(preview);
  deliver(BATCH_SIZE); // request waiting for the min interval
  catchUp.dispose();
  clock.advance(10 * 60 * 1000);
  assert.equal(requests.length, 0);
});
