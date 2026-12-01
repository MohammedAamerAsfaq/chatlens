'use strict';

// Drains WhatsApp's offline backlog after a (re)connect.
//
// When a linked device connects with messages waiting, WhatsApp sends <ib><offline_preview>
// and then hands the backlog over in batches the client must ask for with
// <ib><offline_batch count=N>. Baileys 7.0.0-rc14 asks once (100 stanzas) and never again,
// so a backlog bigger than one batch - and every live message queued behind it - is held
// by WhatsApp until the next reconnect brings one more batch (upstream: Baileys PR #2926).
//
// This asks for the next batch only after the previous one has actually arrived, never on
// a fixed clock, so it cannot flood WhatsApp's servers:
//   - requests start only after WhatsApp announces a backlog (offline_preview) and stop for
//     good when it says the backlog is done (<ib><offline>) or the connection closes;
//   - the next batch is requested once BATCH_SIZE stanzas carrying the `offline` attribute
//     have arrived since the last request, and never sooner than MIN_REQUEST_INTERVAL_MS
//     after it;
//   - if a batch stops part-way, one fallback request is sent after STALL_BASE_MS, then the
//     wait doubles (30s, 60s, 120s, 240s); after MAX_UNANSWERED_REQUESTS in a row with no new
//     stanza at all it stops asking and reports `stalled`;
//   - at most MAX_REQUESTS_PER_CONNECTION requests per connection, then it reports `capped`.

const BATCH_SIZE = 100;
const MIN_REQUEST_INTERVAL_MS = 2000;
const STALL_BASE_MS = 30 * 1000;
const MAX_UNANSWERED_REQUESTS = 4;
const MAX_REQUESTS_PER_CONNECTION = 300;
const PROGRESS_LOG_EVERY_REQUESTS = 10;

class OfflineCatchUp {
  constructor({ sessionId, logger, sendBatchRequest, onGiveUp, timers = { setTimeout, clearTimeout }, now = Date.now }) {
    this.sessionId = sessionId;
    this.logger = logger;
    this.sendBatchRequest = sendBatchRequest;
    this.onGiveUp = onGiveUp || (() => {});
    this.timers = timers;
    this.now = now;
    this.active = false;
    this.finished = false;
    this.timer = null;
  }

  // WhatsApp announced a backlog. Baileys has already sent the first batch request.
  start(previewNode) {
    if (this.active || this.finished) return;
    const attrs = previewNode?.content?.[0]?.attrs || previewNode?.attrs || {};
    this.expected = Number.parseInt(attrs.count, 10) || null;
    this.active = true;
    this.startedAt = this.now();
    this.requests = 1;
    this.received = 0;
    this.receivedSinceRequest = 0;
    this.unansweredRequests = 0;
    this.lastRequestAt = this.startedAt;
    this.logger.info({ sessionId: this.sessionId, expected: this.expected }, 'Offline backlog announced — catching up');
    this._armStallTimer();
  }

  onFrame(frame) {
    if (!this.active || !frame || frame instanceof Uint8Array || !frame.attrs?.offline) return;
    this.received++;
    this.receivedSinceRequest++;
    this.unansweredRequests = 0;
    if (this.receivedSinceRequest >= BATCH_SIZE) this._requestNext('batch received');
    else this._armStallTimer();
  }

  // WhatsApp says the whole backlog has been delivered.
  finish(node) {
    if (!this.active) return;
    const count = Number.parseInt(node?.content?.[0]?.attrs?.count ?? node?.attrs?.count, 10);
    this.logger.info(
      {
        sessionId: this.sessionId, requests: this.requests, received: this.received,
        reported: Number.isNaN(count) ? null : count, seconds: Math.round((this.now() - this.startedAt) / 1000),
      },
      'Offline backlog caught up',
    );
    this.finished = true;
    this.dispose();
  }

  dispose() {
    this.active = false;
    if (this.timer) {
      this.timers.clearTimeout(this.timer);
      this.timer = null;
    }
  }

  _requestNext(why) {
    if (this.requests >= MAX_REQUESTS_PER_CONNECTION) {
      this._giveUp('capped', `Stopped asking WhatsApp for the offline backlog after ${this.requests} batch requests ` +
        `(${this.received} items received) without it saying the backlog was finished.`);
      return;
    }
    const wait = this.lastRequestAt + MIN_REQUEST_INTERVAL_MS - this.now();
    if (wait > 0) {
      this._schedule(wait, () => this._requestNext(why));
      return;
    }
    if (why === 'stalled') this.unansweredRequests++;
    this.requests++;
    this.receivedSinceRequest = 0;
    this.lastRequestAt = this.now();
    if (this.requests % PROGRESS_LOG_EVERY_REQUESTS === 0 || why === 'stalled') {
      this.logger.info(
        { sessionId: this.sessionId, requests: this.requests, received: this.received, expected: this.expected, why },
        'Requesting next offline batch',
      );
    }
    const failed = err => this.logger.warn({ sessionId: this.sessionId, err: err?.message }, 'Offline batch request failed');
    try {
      Promise.resolve(this.sendBatchRequest(BATCH_SIZE)).catch(failed);
    } catch (err) {
      failed(err);
    }
    this._armStallTimer();
  }

  // Fallback for a batch that stops part-way: re-ask after a wait that doubles with every
  // request that brought nothing, and give up after MAX_UNANSWERED_REQUESTS of those.
  _armStallTimer() {
    this._schedule(STALL_BASE_MS * 2 ** this.unansweredRequests, () => {
      if (this.unansweredRequests >= MAX_UNANSWERED_REQUESTS) {
        this._giveUp('stalled', `WhatsApp stopped sending the offline backlog: ${this.unansweredRequests} batch requests ` +
          `in a row brought nothing (${this.received} items received so far). Messages still waiting arrive on the next reconnect.`);
        return;
      }
      this._requestNext('stalled');
    });
  }

  _schedule(ms, fn) {
    if (this.timer) this.timers.clearTimeout(this.timer);
    this.timer = this.timers.setTimeout(() => {
      this.timer = null;
      if (this.active) fn();
    }, ms);
    this.timer?.unref?.();
  }

  _giveUp(reason, message) {
    this.logger.error({ sessionId: this.sessionId, reason, requests: this.requests, received: this.received }, message);
    this.dispose();
    this.onGiveUp({ reason, message, requests: this.requests, received: this.received, expected: this.expected });
  }
}

module.exports = {
  OfflineCatchUp,
  BATCH_SIZE,
  MIN_REQUEST_INTERVAL_MS,
  STALL_BASE_MS,
  MAX_UNANSWERED_REQUESTS,
  MAX_REQUESTS_PER_CONNECTION,
};
