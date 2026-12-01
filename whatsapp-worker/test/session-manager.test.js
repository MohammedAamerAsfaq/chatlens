'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const os = require('os');
const path = require('path');

const { SessionManager } = require('../src/session-manager');

const SESSION_ID = 'test-session';

function makeLogger() {
  return {
    info:  test.mock.fn(),
    warn:  test.mock.fn(),
    error: test.mock.fn(),
    debug: test.mock.fn(),
  };
}

function makeDjangoClient(overrides = {}) {
  return {
    lookupLidMapping:    test.mock.fn(async () => ({ found: false })),
    sendUnresolvedMessage: test.mock.fn(async () => ({ success: true, id: 1, resolution_status: 'pending' })),
    sendWorkerAlert:     test.mock.fn(async () => ({ success: true })),
    sendDroppedMessage:  test.mock.fn(async () => ({ success: true })),
    sendBaileysEvent:    test.mock.fn(async () => ({ success: true })),
    sendMessageIngest:   test.mock.fn(async () => ({ success: true })),
    ...overrides,
  };
}

function makeSessionManager({ djangoClient } = {}) {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'chatlens-worker-test-'));
  const messageLogger = { write: test.mock.fn(), logsDir: tmpDir };
  const logger = makeLogger();
  const ingestionBuffer = {
    enqueue: test.mock.fn(() => ({ id: 1, duplicate: false })),
    markBuildFailed: test.mock.fn(),
    replacePayload: test.mock.fn(),
    db: { prepare: test.mock.fn(() => ({ get: () => ({ status: 'delivered' }) })) },
  };
  const ingestionDispatcher = { dispatchOnce: test.mock.fn(async () => 1) };
  const sm = new SessionManager({
    sessionStorePath: tmpDir,
    djangoClient: djangoClient || makeDjangoClient(),
    messageLogger,
    ingestionBuffer,
    ingestionDispatcher,
    logger,
  });
  const session = {
    sock: {}, // group name / media-download branches are not exercised in these tests
    lidToPhone: {},
    usernameToPhone: {},
    autoDownloadMedia: false,
    knownStuckMessageIds: new Set(),
    consecutiveDecryptFailures: 0,
    consecutiveInitQueryTimeouts: 0,
    connectionUnhealthy: false,
  };
  sm.sessions.set(SESSION_ID, session);
  return { sm, session, logger, messageLogger, djangoClient: sm.djangoClient, ingestionBuffer };
}

let msgCounter = 0;
function makeMsg(overrides = {}) {
  msgCounter += 1;
  return {
    key: { id: `MSG_${msgCounter}`, fromMe: false, remoteJid: '971500000000@s.whatsapp.net', ...(overrides.key || {}) },
    message: { conversation: 'hello' },
    messageTimestamp: 1700000000 + msgCounter,
    pushName: 'Tester',
    ...Object.fromEntries(Object.entries(overrides).filter(([k]) => k !== 'key')),
  };
}

test('group preflight falls back to the participating-group list', async () => {
  const { sm, session } = makeSessionManager();
  const metadata = {
    id: '120003@g.us',
    participants: [{ id: '45617082548317@lid' }],
  };
  session.status = 'connected';
  session.accountIdentity = { lid: '45617082548317:14@lid' };
  session.sock = {
    groupMetadata: async () => { throw new Error('forbidden'); },
    groupFetchAllParticipating: async () => ({ [metadata.id]: metadata }),
  };

  const result = await sm.preflightDestination(SESSION_ID, metadata.id);

  assert.equal(result.destination_type, 'standard_group');
  assert.equal(result.group_metadata.can_send, true);
});

test('full group sync reconciles the authoritative participating-group list', async () => {
  const djangoClient = makeDjangoClient({
    sendGroupUpdate: test.mock.fn(async () => {}),
    reconcileGroups: test.mock.fn(async () => ({ deactivated: 1, active: 2 })),
  });
  const { sm, session } = makeSessionManager({ djangoClient });
  session.accountIdentity = { lid: '45617082548317:14@lid' };
  session.sock = {
    user: { id: '45617082548317:14@lid' },
    groupFetchAllParticipating: test.mock.fn(async () => ({
      '120010@g.us': { id: '120010@g.us', subject: 'First', participants: [] },
      '120011@g.us': { id: '120011@g.us', subject: 'Second', participants: [] },
    })),
  };

  const count = await sm.syncAllGroups(SESSION_ID);

  assert.equal(count, 2);
  assert.equal(djangoClient.sendGroupUpdate.mock.callCount(), 2);
  assert.deepEqual(djangoClient.reconcileGroups.mock.calls[0].arguments, [
    SESSION_ID,
    ['120010@g.us', '120011@g.us'],
  ]);
});

test('failed full group fetch never triggers reconciliation', async () => {
  const djangoClient = makeDjangoClient({
    sendGroupUpdate: test.mock.fn(async () => {}),
    reconcileGroups: test.mock.fn(async () => ({})),
  });
  const { sm, session } = makeSessionManager({ djangoClient });
  session.sock = {
    groupFetchAllParticipating: async () => { throw new Error('rate-overlimit'); },
  };

  await assert.rejects(sm.syncAllGroups(SESSION_ID), /rate-overlimit/);
  assert.equal(djangoClient.reconcileGroups.mock.callCount(), 0);
});

// --- A. Existing inbound phone JID ---------------------------------------
test('A. inbound phone-JID message ingests normally, no unresolved record', async () => {
  const { sm, djangoClient } = makeSessionManager();
  const msg = makeMsg({ key: { fromMe: false, remoteJid: '971500000000@s.whatsapp.net' } });

  const built = await sm._buildPayload(SESSION_ID, msg);

  assert.ok(built, 'expected a built payload');
  assert.equal(built.payload.chat_id, '971500000000@s.whatsapp.net');
  assert.equal(built.payload.direction, 'inbound');
  assert.equal(djangoClient.sendUnresolvedMessage.mock.callCount(), 0);
  assert.equal(djangoClient.lookupLidMapping.mock.callCount(), 0);
});

// --- B. Existing outbound phone JID --------------------------------------
test('B. outbound phone-JID message ingests normally', async () => {
  const { sm, djangoClient } = makeSessionManager();
  const msg = makeMsg({ key: { fromMe: true, remoteJid: '971500000000@s.whatsapp.net' } });

  const built = await sm._buildPayload(SESSION_ID, msg);

  assert.ok(built);
  assert.equal(built.payload.direction, 'outbound');
  assert.equal(djangoClient.sendUnresolvedMessage.mock.callCount(), 0);
});

// --- C. Inbound LID with senderPn ----------------------------------------
test('C. inbound LID with senderPn resolves via source 1 and caches the mapping', async () => {
  const { sm, session, djangoClient } = makeSessionManager();
  const msg = makeMsg({
    key: {
      fromMe: false,
      remoteJid: '16011805913098@lid',
      senderPn: '971544732206@s.whatsapp.net',
    },
  });

  const built = await sm._buildPayload(SESSION_ID, msg);

  assert.ok(built);
  assert.equal(built.payload.chat_id, '971544732206@s.whatsapp.net');
  assert.equal(session.lidToPhone['16011805913098@lid'], '971544732206@s.whatsapp.net');
  assert.equal(djangoClient.lookupLidMapping.mock.callCount(), 0);
  assert.equal(djangoClient.sendUnresolvedMessage.mock.callCount(), 0);
});

// --- D. Group LID participant with participantPn -------------------------
test('D. group message from an unresolvable-cache LID participant resolves via participantPn', async () => {
  const { sm, session } = makeSessionManager();
  const msg = makeMsg({
    key: {
      fromMe: false,
      remoteJid: '120363000000000000@g.us',
      participant: '43190593786026@lid',
      participantPn: '971521962376@s.whatsapp.net',
    },
  });

  const built = await sm._buildPayload(SESSION_ID, msg);

  assert.ok(built);
  assert.equal(built.payload.chat_type, 'group');
  assert.equal(built.payload.sender_number, '971521962376');
  assert.equal(session.lidToPhone['43190593786026@lid'], '971521962376@s.whatsapp.net');
});

// --- C2/D2. Same as C/D but with Baileys 7.x's actual field names ---------
// senderPn/participantPn were renamed to remoteJidAlt/participantAlt in the
// installed Baileys version (7.0.0-rc14) - these two guard the additive
// fallback added 2026-10-22 against a regression back to the all-drops state
// these were written to catch (see git log for that commit).
test('C2. inbound LID with remoteJidAlt (Baileys 7.x field name) resolves via source 1', async () => {
  const { sm, session, djangoClient } = makeSessionManager();
  const msg = makeMsg({
    key: {
      fromMe: false,
      remoteJid: '16011805913098@lid',
      remoteJidAlt: '971544732206@s.whatsapp.net',
    },
  });

  const built = await sm._buildPayload(SESSION_ID, msg);

  assert.ok(built);
  assert.equal(built.payload.chat_id, '971544732206@s.whatsapp.net');
  assert.equal(session.lidToPhone['16011805913098@lid'], '971544732206@s.whatsapp.net');
  assert.equal(djangoClient.lookupLidMapping.mock.callCount(), 0);
  assert.equal(djangoClient.sendUnresolvedMessage.mock.callCount(), 0);
});

test('D2. group message with participantAlt (Baileys 7.x field name) resolves via source 1', async () => {
  const { sm, session } = makeSessionManager();
  const msg = makeMsg({
    key: {
      fromMe: false,
      remoteJid: '120363319193945178@g.us',
      participant: '48130041090142@lid',
      participantAlt: '94785851905@s.whatsapp.net',
    },
  });

  const built = await sm._buildPayload(SESSION_ID, msg);

  assert.ok(built);
  assert.equal(built.payload.chat_type, 'group');
  assert.equal(built.payload.sender_number, '94785851905');
  assert.equal(session.lidToPhone['48130041090142@lid'], '94785851905@s.whatsapp.net');
});

// --- E. Outbound LID — memory cache hit -----------------------------------
test('E. outbound LID resolves from a warm in-memory cache without a Django lookup', async () => {
  const { sm, djangoClient, session } = makeSessionManager();
  session.lidToPhone['16011805913098@lid'] = '971544732206@s.whatsapp.net';
  const msg = makeMsg({ key: { fromMe: true, remoteJid: '16011805913098@lid' } });

  const built = await sm._buildPayload(SESSION_ID, msg);

  assert.ok(built);
  assert.equal(built.payload.chat_id, '971544732206@s.whatsapp.net');
  assert.equal(djangoClient.lookupLidMapping.mock.callCount(), 0);
});

// --- F. Outbound LID — cache miss, persisted Django mapping hit ----------
test('F. outbound LID with a cold cache resolves via the persisted Django mapping (source 3)', async () => {
  const djangoClient = makeDjangoClient({
    lookupLidMapping: test.mock.fn(async () => ({
      found: true, lid_jid: '16011805913098@lid', phone_jid: '971544732206@s.whatsapp.net',
    })),
  });
  const { sm, session } = makeSessionManager({ djangoClient });
  const msg = makeMsg({ key: { fromMe: true, remoteJid: '16011805913098@lid' } });

  const built = await sm._buildPayload(SESSION_ID, msg);

  assert.ok(built, 'message must be ingested normally, not preserved as unresolved');
  assert.equal(built.payload.chat_id, '971544732206@s.whatsapp.net');
  assert.equal(djangoClient.lookupLidMapping.mock.callCount(), 1);
  assert.equal(session.lidToPhone['16011805913098@lid'], '971544732206@s.whatsapp.net');
  assert.equal(djangoClient.sendUnresolvedMessage.mock.callCount(), 0);
});

// --- G. Outbound LID — no mapping anywhere --------------------------------
test('G. outbound LID with no mapping anywhere is preserved unresolved, not dropped', async () => {
  const djangoClient = makeDjangoClient({
    lookupLidMapping: test.mock.fn(async () => ({ found: false })),
  });
  const { sm } = makeSessionManager({ djangoClient });
  const msg = makeMsg({
    key: { fromMe: true, remoteJid: '16011805913098@lid', id: 'MSG_G' },
    message: { conversation: '5100' },
  });

  const built = await sm._buildPayload(SESSION_ID, msg);

  assert.equal(built, null, 'must not be dropped as a normal payload — must return null via preserve path');
  assert.equal(djangoClient.sendUnresolvedMessage.mock.callCount(), 1);
  const [, sentPayload] = djangoClient.sendUnresolvedMessage.mock.calls[0].arguments;
  assert.equal(sentPayload.reason, 'unresolvable_lid');
  assert.equal(sentPayload.message_text, '5100');
  assert.equal(sentPayload.provider_message_id, 'MSG_G');
  assert.equal(sentPayload.lid_jid, '16011805913098@lid');
  assert.ok(sentPayload.raw_payload, 'full recoverable payload must be included, not just the key');
  assert.equal(djangoClient.sendDroppedMessage.mock.callCount(), 0, 'must not duplicate into DroppedMessage');
});

// --- J. Django persistent-mapping lookup failure --------------------------
test('J. a lookupLidMapping failure preserves the message unresolved instead of guessing', async () => {
  const djangoClient = makeDjangoClient({
    lookupLidMapping: test.mock.fn(async () => { throw new Error('timeout'); }),
  });
  const { sm, logger, session } = makeSessionManager({ djangoClient });
  const msg = makeMsg({ key: { fromMe: true, remoteJid: '16011805913098@lid' } });

  const built = await sm._buildPayload(SESSION_ID, msg);

  assert.equal(built, null);
  assert.equal(djangoClient.sendUnresolvedMessage.mock.callCount(), 1);
  assert.equal(session.lidToPhone['16011805913098@lid'], undefined, 'must not cache a guessed/partial mapping');
  assert.ok(
    logger.warn.mock.calls.some(c => /lookupLidMapping failed/.test(c.arguments[1] || '')),
    'the lookup failure itself must be logged, not swallowed',
  );
});

// --- K. unresolved-message persistence failure ----------------------------
test('K. a sendUnresolvedMessage failure raises a WorkerAlert, not a silent success', async () => {
  const djangoClient = makeDjangoClient({
    lookupLidMapping: test.mock.fn(async () => ({ found: false })),
    sendUnresolvedMessage: test.mock.fn(async () => { throw new Error('django unreachable'); }),
  });
  const { sm, logger } = makeSessionManager({ djangoClient });
  const msg = makeMsg({ key: { fromMe: true, remoteJid: '16011805913098@lid' } });

  const built = await sm._buildPayload(SESSION_ID, msg);

  assert.equal(built, null);
  assert.equal(djangoClient.sendWorkerAlert.mock.callCount(), 1);
  const [, alertPayload] = djangoClient.sendWorkerAlert.mock.calls[0].arguments;
  assert.equal(alertPayload.alert_type, 'unresolved_message_failed');
  assert.ok(
    logger.error.mock.calls.some(c => /Failed to preserve unresolved message/.test(c.arguments[1] || '')),
  );
});

// --- L. malformed / unexpected _buildPayload failure is explicitly recorded ---
test('L. an unexpected _buildPayload failure is retained in the Ingestion Buffer', async () => {
  const { sm, djangoClient, ingestionBuffer } = makeSessionManager();
  sm._buildPayload = test.mock.fn(async () => { throw new Error('jidNormalizedUser exploded'); });
  const msg = makeMsg({ key: { id: 'MSG_L' } });

  await sm._forwardMessage(SESSION_ID, msg);

  assert.equal(djangoClient.sendDroppedMessage.mock.callCount(), 0);
  assert.equal(ingestionBuffer.markBuildFailed.mock.callCount(), 1);
  assert.match(ingestionBuffer.markBuildFailed.mock.calls[0].arguments[1].message, /jidNormalizedUser exploded/);
});

// --- M. history-sync unresolved LID preserves original timestamp/source ------
test('M. an unresolvable history-sync LID message is preserved unresolved with is_history set', async () => {
  const djangoClient = makeDjangoClient({
    lookupLidMapping: test.mock.fn(async () => ({ found: false })),
  });
  const { sm } = makeSessionManager({ djangoClient });
  const originalTs = 1700000123;
  const msg = makeMsg({
    key: { fromMe: true, remoteJid: '16011805913098@lid', id: 'MSG_M' },
    message: { conversation: 'old stock list' },
    messageTimestamp: originalTs,
  });

  const built = await sm._buildPayload(SESSION_ID, msg, { isHistory: true });

  assert.equal(built, null);
  assert.equal(djangoClient.sendUnresolvedMessage.mock.callCount(), 1);
  const [, sentPayload] = djangoClient.sendUnresolvedMessage.mock.calls[0].arguments;
  assert.equal(sentPayload.is_history, true);
  assert.equal(sentPayload.raw_payload.is_history, true);
  assert.equal(sentPayload.message_time, new Date(originalTs * 1000).toISOString());
});

test('N. history callbacks are processed serially per session', async () => {
  const { sm } = makeSessionManager();
  let releaseFirst;
  const firstBlocked = new Promise(resolve => { releaseFirst = resolve; });
  let active = 0;
  let maxActive = 0;
  const order = [];

  sm._forwardHistoryBatch = test.mock.fn(async (_sessionId, messages) => {
    active += 1;
    maxActive = Math.max(maxActive, active);
    order.push(messages[0].key.id);
    if (messages[0].key.id === 'FIRST') await firstBlocked;
    active -= 1;
  });

  const first = sm._enqueueHistoryBatch(SESSION_ID, [makeMsg({ key: { id: 'FIRST' } })]);
  await new Promise(resolve => setImmediate(resolve));
  const second = sm._enqueueHistoryBatch(SESSION_ID, [makeMsg({ key: { id: 'SECOND' } })]);
  await new Promise(resolve => setImmediate(resolve));

  assert.equal(maxActive, 1);
  assert.deepEqual(order, ['FIRST']);
  releaseFirst();
  await Promise.all([first, second]);
  assert.deepEqual(order, ['FIRST', 'SECOND']);
  assert.equal(maxActive, 1);
});

test('O. a history chunk emits summaries instead of one event per message', async () => {
  const { sm, djangoClient, messageLogger } = makeSessionManager();
  const messages = [makeMsg(), makeMsg(), makeMsg()];

  await sm._forwardHistoryBatch(SESSION_ID, messages, {
    sourceEvent: 'messaging-history.set',
    received: 50,
  });

  assert.equal(djangoClient.sendBaileysEvent.mock.callCount(), 2);
  assert.equal(djangoClient.sendBaileysEvent.mock.calls[0].arguments[1].event_type, 'messaging-history.set');
  assert.equal(djangoClient.sendBaileysEvent.mock.calls[0].arguments[1].metadata.processing, 3);
  assert.equal(djangoClient.sendBaileysEvent.mock.calls[1].arguments[1].event_type, 'history_batch_queued');
  assert.equal(djangoClient.sendBaileysEvent.mock.calls[1].arguments[1].metadata.chunk_size, 3);
  assert.equal(messageLogger.write.mock.callCount(), 3);
});

test('P. worker shutdown closes sockets without logging linked devices out', async () => {
  const { sm, session } = makeSessionManager();
  const end = test.mock.fn();
  const logout = test.mock.fn();
  session.sock = { end, logout };
  session.idleTimer = setInterval(() => {}, 10000);
  session.reconnectTimer = setTimeout(() => {}, 10000);
  session.watchdogTimer = setTimeout(() => {}, 10000);
  session.historyIngestChain = Promise.resolve();

  await sm.shutdown();

  assert.equal(sm.shuttingDown, true);
  assert.equal(end.mock.callCount(), 1);
  assert.equal(logout.mock.callCount(), 0);
  assert.equal(session.sock, null);
  assert.equal(session.idleTimer, null);
  assert.equal(session.reconnectTimer, null);
  assert.equal(session.watchdogTimer, null);
});

// ── Connection reliability: handshake failures, silent sessions, refused connections ──

function makeOpenSession(overrides = {}) {
  const djangoClient = makeDjangoClient({ sendSessionStatus: test.mock.fn(async () => ({ success: true })) });
  const { sm, session } = makeSessionManager({ djangoClient });
  Object.assign(session, {
    status: 'connected',
    sock: { end: test.mock.fn() },
    reconnectAttempts: 0,
    openedSinceConnect: true,
    failedConnects: 0,
    refusedAlertSent: false,
    whatsAppWebVersion: [2, 3000, 1043857760],
    connectedAt: 0,
    lastMessageAt: null,
    recentMessageTimes: [],
    silenceRecoveries: 0,
    ...overrides,
  });
  return { sm, session, djangoClient };
}

const MINUTE = 60 * 1000;

test('Q. a failed post-connect handshake forces a reconnect, backed off per repeat', () => {
  const { sm, session } = makeOpenSession();

  sm._inspectBaileysLogArgs(SESSION_ID, ["unexpected error in 'init queries'"], 50);
  assert.equal(session.sock.end.mock.callCount(), 1);
  assert.equal(session.reconnectAttempts, 0);

  sm._inspectBaileysLogArgs(SESSION_ID, ["unexpected error in 'init queries'"], 50);
  assert.equal(session.sock.end.mock.callCount(), 2);
  assert.equal(session.reconnectAttempts, 1, 'second failure in a row waits longer');

  sm._recordHealthySignal(SESSION_ID);
  assert.equal(session.consecutiveInitQueryTimeouts, 0, 'a real message resets the backoff');
});

test('R. a busy session that goes quiet is reconnected and alerted, a quiet one never', () => {
  const start = 10 * 60 * MINUTE;
  const busy = makeOpenSession({ connectedAt: start - 60 * MINUTE });
  busy.sm._recordIncomingMessages(busy.session, 60, start);

  assert.equal(busy.sm._checkSilence(SESSION_ID, start + 14 * MINUTE), false);
  assert.equal(busy.sm._checkSilence(SESSION_ID, start + 15 * MINUTE), true);
  assert.equal(busy.session.sock.end.mock.callCount(), 1);
  const alert = busy.djangoClient.sendWorkerAlert.mock.calls.at(-1).arguments[1];
  assert.equal(alert.alert_type, 'silent_session');
  assert.match(alert.message, /No messages for 15 minutes/);

  // Still silent after the reconnect: the next attempt waits twice as long.
  busy.session.connectedAt = start + 15 * MINUTE;
  assert.equal(busy.sm._checkSilence(SESSION_ID, start + 40 * MINUTE), false);
  assert.equal(busy.sm._checkSilence(SESSION_ID, start + 45 * MINUTE), true);

  // A message arriving resets it.
  busy.sm._recordIncomingMessages(busy.session, 1, start + 46 * MINUTE);
  assert.equal(busy.session.silenceRecoveries, 0);

  const quiet = makeOpenSession({ connectedAt: start - 60 * MINUTE });
  quiet.sm._recordIncomingMessages(quiet.session, 5, start);
  assert.equal(quiet.sm._checkSilence(SESSION_ID, start + 90 * MINUTE), false);
  assert.equal(quiet.session.sock.end.mock.callCount(), 0);
});

test('S. repeated refused connections raise one alert with the 405 version hint', async () => {
  const { sm, session, djangoClient } = makeOpenSession({ status: 'disconnected', openedSinceConnect: false });

  await sm._recordConnectionClosed(SESSION_ID, 405);
  await sm._recordConnectionClosed(SESSION_ID, 405);
  assert.equal(djangoClient.sendWorkerAlert.mock.callCount(), 0);

  await sm._recordConnectionClosed(SESSION_ID, 405);
  await sm._recordConnectionClosed(SESSION_ID, 405);
  assert.equal(djangoClient.sendWorkerAlert.mock.callCount(), 1, 'one alert per outage, not per attempt');
  const alert = djangoClient.sendWorkerAlert.mock.calls[0].arguments[1];
  assert.equal(alert.alert_type, 'connection_refused');
  assert.match(alert.message, /WHATSAPP_WEB_VERSION/);
  assert.match(alert.message, /2,3000,1043857760/);
  const status = djangoClient.sendSessionStatus.mock.calls.at(-1).arguments[1];
  assert.equal(status.connection_unhealthy, true);

  // A close after a successful open is a normal drop, not a refusal.
  session.openedSinceConnect = true;
  await sm._recordConnectionClosed(SESSION_ID, 500);
  assert.equal(session.failedConnects, 0);
});

test('T. offline catch-up is wired to the socket and stops when the connection closes', () => {
  const { EventEmitter } = require('events');
  const { sm, session } = makeOpenSession();
  const sock = { ws: new EventEmitter(), ev: new EventEmitter(), sendNode: test.mock.fn(async () => {}) };

  const catchUp = sm._attachOfflineCatchUp(SESSION_ID, sock);
  assert.equal(session.offlineCatchUp, catchUp);

  sock.ws.emit('CB:ib,,offline_preview', { tag: 'ib', attrs: {}, content: [{ tag: 'offline_preview', attrs: { count: '300' } }] });
  for (let i = 0; i < 40; i++) sock.ws.emit('frame', { tag: 'message', attrs: { offline: '1' } });
  sock.ws.emit('frame', { tag: 'message', attrs: {} });
  assert.equal(catchUp.received, 40, 'only offline stanzas are counted');
  assert.equal(catchUp.active, true);

  sock.ev.emit('connection.update', { connection: 'close' });
  assert.equal(catchUp.active, false);
  assert.equal(sock.sendNode.mock.callCount(), 0);
});
