import { test } from 'node:test';
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { spawn } from 'node:child_process';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { initialize, controlCommand } from './pause-control.mjs';
import { deliver } from './receipt.mjs';
import { postImporterIntent } from './importer-http.mjs';
import { createServer } from 'node:http';

test('lost receipt stays uncertain, identity-matched created stays final, pause stops work', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-receipt-basic-'));
  const control = join(dir, 'control.sqlite');
  const db = new DatabaseSync(join(dir, 'receipts.sqlite'));
  initialize(control);
  controlCommand(control, 'resume');
  let calls = 0;
  const send = async () => { calls++; throw Error('lost response'); };
  try {
    assert.equal(await deliver(db, 'first', send, control), 'uncertain');
    assert.equal(await deliver(db, 'first', send, control), 'uncertain');
    assert.equal(calls, 1);
    assert.equal(await deliver(db, 'second', async () => ({ outcome: 'created', source_item_id: 'satire:second' }), control), 'held');
    assert.equal(await deliver(db, 'second', send, control), 'held');
    assert.equal(calls, 1);
    assert.equal(controlCommand(control, 'status'), 'not_quiesced');
  } finally { db.close(); rmSync(dir, { recursive: true, force: true }); }
});

test('matching created response commits receipt before clearing only its own marker', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-receipt-terminal-'));
  const control = join(dir, 'control.sqlite');
  const db = new DatabaseSync(join(dir, 'receipts.sqlite'));
  initialize(control);
  controlCommand(control, 'resume');
  try {
    assert.equal(await deliver(db, 'intent', async () => ({ outcome: 'created', source_item_id: 'satire:intent' }), control), 'created');
    assert.equal(db.prepare('SELECT outcome FROM receipts WHERE id=?').get('intent').outcome, 'created');
    assert.equal(controlCommand(control, 'status'), 'active');
  } finally { db.close(); rmSync(dir, { recursive: true, force: true }); }
});

test('identity-bound duplicate is terminal; direct generic responses each stay uncertain without replay', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-receipt-duplicate-'));
  const control = join(dir, 'control.sqlite');
  const db = new DatabaseSync(join(dir, 'receipts.sqlite'));
  initialize(control);
  controlCommand(control, 'resume');
  try {
    assert.equal(await deliver(db, 'dup', async () => ({ outcome: 'duplicate', source_item_id: 'satire:dup' }), control), 'duplicate');
    assert.equal(db.prepare('SELECT outcome FROM receipts WHERE id=?').get('dup').outcome, 'duplicate');
  } finally { db.close(); rmSync(dir, { recursive: true, force: true }); }
});

test('missing identity, boolean, and unknown direct responses each retain uncertainty and do not replay', async () => {
  for (const [id, response] of [
    ['missing', { outcome: 'created' }],
    ['boolean', true],
    ['unknown', { outcome: 'complete', source_item_id: 'satire:unknown' }],
  ]) {
    const dir = mkdtempSync(join(tmpdir(), `waagd-receipt-generic-${id}-`));
    const control = join(dir, 'control.sqlite');
    const db = new DatabaseSync(join(dir, 'receipts.sqlite'));
    initialize(control);
    const controlDb = new DatabaseSync(control);
    controlCommand(control, 'resume');
    let calls = 0;
    const send = async () => { calls++; return response; };
    try {
      assert.equal(await deliver(db, id, send, control), 'uncertain');
      assert.equal(calls, 1, `${id} callback runs on its isolated admission`);
      assert.equal(db.prepare('SELECT outcome FROM receipts WHERE id=?').get(id).outcome, 'uncertain');
      assert.equal(controlDb.prepare('SELECT count(*) AS n FROM unresolved').get().n, 1);
      assert.equal(controlCommand(control, 'status'), 'not_quiesced');
      assert.equal(await deliver(db, id, send, control), 'uncertain');
      assert.equal(calls, 1, `${id} retry does not invoke callback again`);
      assert.equal(db.prepare('SELECT outcome FROM receipts WHERE id=?').get(id).outcome, 'uncertain');
      assert.equal(controlDb.prepare('SELECT count(*) AS n FROM unresolved').get().n, 1);
    } finally { controlDb.close(); db.close(); rmSync(dir, { recursive: true, force: true }); }
  }
});

test('terminal receipt commit failure keeps uncertainty and prevents replay', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-receipt-commit-fail-'));
  const control = join(dir, 'control.sqlite');
  const db = new DatabaseSync(join(dir, 'receipts.sqlite'));
  initialize(control);
  controlCommand(control, 'resume');
  let sends = 0;
  try {
    db.exec("CREATE TABLE receipts (id TEXT PRIMARY KEY, outcome TEXT NOT NULL, updated INTEGER NOT NULL) STRICT");
    db.exec("CREATE TRIGGER reject_terminal BEFORE UPDATE OF outcome ON receipts WHEN NEW.outcome IN ('created','duplicate') BEGIN SELECT RAISE(ABORT, 'receipt write rejected'); END");
    assert.equal(await deliver(db, 'intent', async () => { sends++; return { outcome: 'created', source_item_id: 'satire:intent' }; }, control), 'uncertain');
    assert.equal(db.prepare('SELECT outcome FROM receipts WHERE id=?').get('intent').outcome, 'uncertain');
    assert.equal(await deliver(db, 'intent', async () => { sends++; return { outcome: 'created', source_item_id: 'satire:intent' }; }, control), 'uncertain');
    assert.equal(sends, 1);
    assert.equal(controlCommand(control, 'status'), 'not_quiesced');
  } finally { db.close(); rmSync(dir, { recursive: true, force: true }); }
});

test('mismatched and generic outcomes retain uncertainty and never replay', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-receipt-identity-'));
  const control = join(dir, 'control.sqlite');
  const db = new DatabaseSync(join(dir, 'receipts.sqlite'));
  initialize(control);
  controlCommand(control, 'resume');
  let sends = 0;
  try {
    assert.equal(await deliver(db, 'intent', async () => { sends++; return { outcome: 'created', source_item_id: 'satire:other' }; }, control), 'uncertain');
    assert.equal(db.prepare('SELECT outcome FROM receipts WHERE id=?').get('intent').outcome, 'uncertain');
    assert.equal(await deliver(db, 'intent', async () => { sends++; return { outcome: 'created', source_item_id: 'satire:intent' }; }, control), 'uncertain');
    assert.equal(sends, 1);
    assert.equal(controlCommand(control, 'status'), 'not_quiesced');
  } finally { db.close(); rmSync(dir, { recursive: true, force: true }); }
});

test('durably held before send can retry after resume', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-receipt-held-'));
  const control = join(dir, 'control.sqlite');
  const db = new DatabaseSync(join(dir, 'receipts.sqlite'));
  initialize(control);
  let calls = 0;
  try {
    const send = async () => { calls++; return { outcome: 'created', source_item_id: 'satire:intent' }; };
    assert.equal(await deliver(db, 'intent', send, control), 'held');
    assert.equal(db.prepare('SELECT outcome FROM receipts WHERE id=?').get('intent').outcome, 'held');
    assert.equal(calls, 0);
    controlCommand(control, 'resume');
    assert.equal(await deliver(db, 'intent', send, control), 'created');
    assert.equal(calls, 1);
  } finally { db.close(); rmSync(dir, { recursive: true, force: true }); }
});

test('pause committed on a separate connection after marker commit blocks the effect', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-receipt-pause-window-'));
  const control = join(dir, 'control.sqlite');
  const db = new DatabaseSync(join(dir, 'receipts.sqlite'));
  initialize(control);
  controlCommand(control, 'resume');
  let entered;
  const atBarrier = new Promise(resolve => { entered = resolve; });
  let release;
  const resumeAtBarrier = new Promise(resolve => { release = resolve; });
  let sends = 0;
  try {
    const pending = deliver(db, 'intent', async () => { sends++; return { outcome: 'created', source_item_id: 'satire:intent' }; }, control, { afterMarkerCommit: async () => { entered(); await resumeAtBarrier; } });
    await atBarrier;
    const observer = new DatabaseSync(control);
    try { assert.equal(observer.prepare('SELECT count(*) AS n FROM unresolved').get().n, 1); }
    finally { observer.close(); }
    assert.equal(controlCommand(control, 'pause'), 'not_quiesced');
    release();
    assert.equal(await pending, 'held');
    assert.equal(sends, 0);
    assert.equal(db.prepare('SELECT outcome FROM receipts WHERE id=?').get('intent').outcome, 'held');
  } finally { db.close(); rmSync(dir, { recursive: true, force: true }); }
});

test('delivery that observes an uncertain same-intent receipt exits before terminal commit and never waits to replay', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-receipt-stale-uncertain-'));
  const control = join(dir, 'control.sqlite');
  const db = new DatabaseSync(join(dir, 'receipts.sqlite'));
  initialize(control);
  controlCommand(control, 'resume');
  let entered, release;
  const atSend = new Promise(resolve => { entered = resolve; });
  const sendGate = new Promise(resolve => { release = resolve; });
  let sends = 0;
  try {
    const first = deliver(db, 'intent', async () => {
      sends++;
      entered();
      await sendGate;
      return { outcome: 'created', source_item_id: 'satire:intent' };
    }, control);
    await atSend;
    // The first delivery has durably inserted `uncertain` and is still in its send.
    // A second delivery must return that state synchronously, not queue a later send.
    assert.equal(db.prepare('SELECT outcome FROM receipts WHERE id=?').get('intent').outcome, 'uncertain');
    assert.equal(await deliver(db, 'intent', async () => { sends++; return { outcome: 'created', source_item_id: 'satire:intent' }; }, control), 'uncertain');
    assert.equal(sends, 1);
    release();
    assert.equal(await first, 'created');
    assert.equal(db.prepare('SELECT outcome FROM receipts WHERE id=?').get('intent').outcome, 'created');
    assert.equal(sends, 1);
  } finally { release?.(); db.close(); rmSync(dir, { recursive: true, force: true }); }
});

test('same-intent concurrency across two child processes sends once and commits a durable outcome', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-receipt-process-race-'));
  const control = join(dir, 'control.sqlite');
  const receipts = join(dir, 'receipts.sqlite');
  const gate = join(dir, 'start');
  const ready = [join(dir, 'ready-0'), join(dir, 'ready-1')];
  const sends = join(dir, 'sends');
  const db = new DatabaseSync(receipts);
  initialize(control);
  controlCommand(control, 'resume');
  const childScript = `
    import { DatabaseSync } from 'node:sqlite';
    import { existsSync, appendFileSync, writeFileSync } from 'node:fs';
    import { deliver } from ${JSON.stringify(new URL('./receipt.mjs', import.meta.url).href)};
    const [control, receipts, gate, sends, ready] = process.argv.slice(1);
    const db = new DatabaseSync(receipts, { timeout: 5000 });
    writeFileSync(ready, 'ready');
    while (!existsSync(gate)) await new Promise(resolve => setTimeout(resolve, 2));
    const result = await deliver(db, 'intent', async () => {
      appendFileSync(sends, 'send\\n');
      await new Promise(resolve => setTimeout(resolve, 100));
      return { outcome: 'created', source_item_id: 'satire:intent' };
    }, control);
    db.close();
    process.stdout.write(result);
  `;
  const children = [];
  try {
    for (let i = 0; i < 2; i++) {
      children.push(spawn(process.execPath, ['--input-type=module', '-e', childScript, control, receipts, gate, sends, ready[i]], {
        stdio: ['ignore', 'pipe', 'pipe'],
      }));
    }
    const readyDeadline = Date.now() + 10_000;
    while ((!existsSync(ready[0]) || !existsSync(ready[1])) && Date.now() < readyDeadline) await new Promise(resolve => setTimeout(resolve, 2));
    assert.ok(existsSync(ready[0]) && existsSync(ready[1]), 'both child processes reached the IPC barrier');
    writeFileSync(gate, 'go');
    const results = await Promise.all(children.map(readChildOutput));
    assert.deepEqual(results.sort(), ['created', 'uncertain']);
    assert.equal(readFileSync(sends, 'utf8').trim().split(/\\n/).length, 1);
    assert.equal(db.prepare('SELECT outcome FROM receipts WHERE id=?').get('intent').outcome, 'created');
    assert.equal(controlCommand(control, 'status'), 'active');
    assert.equal(db.prepare('SELECT count(*) AS n FROM receipts').get().n, 1);
  } finally {
    for (const child of children) if (child.exitCode === null) child.kill('SIGKILL');
    db.close();
    rmSync(dir, { recursive: true, force: true });
  }
});

function readChildOutput(child) {
  return new Promise((resolve, reject) => {
    let stdout = '', stderr = '';
    child.stdout.setEncoding('utf8').on('data', chunk => stdout += chunk);
    child.stderr.setEncoding('utf8').on('data', chunk => stderr += chunk);
    child.on('error', reject);
    child.on('close', code => code === 0 ? resolve(stdout) : reject(new Error(`child exited ${code}: ${stderr}`)));
  });
}
