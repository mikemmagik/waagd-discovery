// Offline cross-runtime tests; all databases live in a disposable temp directory.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { mkdtempSync, mkdirSync, rmSync, statSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';
import { setTimeout as delay } from 'node:timers/promises';
import { initialize, controlCommand, openExisting, withAdmission, recordUnresolved } from './pause-control.mjs';
import { deliver } from './receipt.mjs';

const root = dirname(fileURLToPath(import.meta.url));

test('control open does not recreate authority replaced after descriptor validation', () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-no-create-'));
  const path = join(dir, 'control.sqlite');
  try {
    initialize(path);
    assert.throws(() => openExisting(path, () => {
      rmSync(path);
      mkdirSync(path);
    }));
    assert.equal(statSync(path).isDirectory(), true);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test('Node owner death leaves durable uncertainty across Python and Node control restart', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-node-crash-'));
  const path = join(dir, 'control.sqlite');
  const accepted = join(dir, 'accepted');
  const ready = join(dir, 'ready');
  let owner;
  try {
    initialize(path);
    controlCommand(path, 'resume');
    const script = `
      import { withAdmission } from ${JSON.stringify(new URL('./pause-control.mjs', import.meta.url).href)};
      import { writeFileSync } from 'node:fs';
      const [path, accepted, ready] = process.argv.slice(1);
      await withAdmission(path, async () => {
        writeFileSync(accepted, 'accepted');
        writeFileSync(ready, 'ready');
        while (true) await new Promise(resolve => setTimeout(resolve, 1000));
      });
    `;
    owner = spawn(process.execPath, ['--input-type=module', '-e', script, path, accepted, ready]);
    const deadline = Date.now() + 10_000;
    while (!statSync(ready, { throwIfNoEntry: false }) && owner.exitCode === null && Date.now() < deadline) await delay(10);
    assert.equal(statSync(ready, { throwIfNoEntry: false })?.isFile(), true, 'effect reached its barrier');
    assert.equal(statSync(accepted, { throwIfNoEntry: false })?.isFile(), true);
    owner.kill('SIGKILL');
    await output(owner).catch(() => {});
    assert.equal(await output(python(path, 'status')), 'not_quiesced');
    assert.equal(await output(python(path, 'pause')), 'not_quiesced');
    assert.equal(controlCommand(path, 'status'), 'not_quiesced');
    assert.equal(controlCommand(path, 'resume'), 'not_quiesced');
    const db = new DatabaseSync(path);
    assert.equal(db.prepare('SELECT paused FROM control WHERE id=1').get().paused, 1);
    assert.equal(db.prepare('SELECT count(*) AS count FROM unresolved').get().count, 1);
    db.close();
    assert.equal(statSync(accepted).isFile(), true);
  } finally {
    if (owner && owner.exitCode === null) {
      owner.kill('SIGKILL');
      await output(owner).catch(() => {});
    }
    rmSync(dir, { recursive: true, force: true });
  }
});

function python(path, action) {
  return spawn('python3', ['-m', 'waagd_discovery.shared_pause', action, path], {
    env: { ...process.env, PYTHONPATH: join(root, '../../src') }, stdio: ['ignore', 'pipe', 'pipe'],
  });
}
function output(child) {
  return new Promise((resolve, reject) => {
    let out = '', err = '';
    if (child.exitCode !== null || child.signalCode !== null) {
      if (child.exitCode === 0) resolve(out.trim());
      else reject(new Error(`child exited ${child.signalCode ?? child.exitCode}`));
      return;
    }
    child.stdout.on('data', chunk => out += chunk);
    child.stderr.on('data', chunk => err += chunk);
    child.on('error', reject);
    child.on('close', code => code === 0 ? resolve(out.trim()) : reject(new Error(err)));
  });
}

test('normal callback return retains unresolved admission and blocks resume', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-normal-return-'));
  const path = join(dir, 'control.sqlite');
  try {
    initialize(path);
    controlCommand(path, 'resume');
    assert.equal(await withAdmission(path, () => 'finished'), 'finished');
    assert.equal(controlCommand(path, 'pause'), 'not_quiesced');
    assert.equal(controlCommand(path, 'resume'), 'not_quiesced');
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

 test('Node unresolved latch is pre-spawn, append-only, and refuses paused admission', () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-latch-api-'));
  const path = join(dir, 'control.sqlite');
  try {
    initialize(path);
    controlCommand(path, 'resume');
    assert.match(recordUnresolved(path), /^[0-9a-f-]{36}$/);
    assert.equal(recordUnresolved(path), null, 'no second effect can start under uncertainty');
    assert.equal(controlCommand(path, 'pause'), 'not_quiesced');
    assert.equal(controlCommand(path, 'resume'), 'not_quiesced');
    const reopened = openExisting(path);
    assert.equal(reopened.prepare('SELECT count(*) AS count FROM unresolved').get().count, 1);
    reopened.close();
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test('durable latch survives owner death while a spawned Node child acts afterward', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-latched-child-'));
  const path = join(dir, 'control.sqlite');
  const ready = join(dir, 'ready');
  const marker = join(dir, 'survivor-effect');
  let owner;
  try {
    initialize(path);
    controlCommand(path, 'resume');
    const script = `
      import subprocess, sys, time
      from pathlib import Path
      from waagd_discovery.shared_pause import record_unresolved
      control, ready, marker = map(Path, sys.argv[1:])
      assert record_unresolved(control)
      code = "setTimeout(() => require('node:fs').writeFileSync(process.argv[1], 'survived'), 350)"
      subprocess.Popen(['node', '-e', code, str(marker)], start_new_session=True)
      ready.write_text('spawned')
      while True: time.sleep(1)
    `.trim().replace(/^      /gm, '');
    owner = spawn('python3', ['-c', script, path, ready, marker], {
      env: { ...process.env, PYTHONPATH: join(root, '../../src') },
      stdio: ['ignore', 'ignore', 'pipe'],
    });
    const deadline = Date.now() + 10_000;
    while (!statSync(ready, { throwIfNoEntry: false }) && owner.exitCode === null && Date.now() < deadline) await delay(10);
    assert.equal(statSync(ready, { throwIfNoEntry: false })?.isFile(), true, 'record committed before child spawn');
    owner.kill('SIGKILL');
    await output(owner).catch(() => {});
    assert.equal(await output(python(path, 'pause')), 'not_quiesced');
    assert.equal(await output(python(path, 'status')), 'not_quiesced');
    assert.equal(controlCommand(path, 'resume'), 'not_quiesced');
    const effectDeadline = Date.now() + 10_000;
    while (!statSync(marker, { throwIfNoEntry: false }) && Date.now() < effectDeadline) await delay(10);
    assert.equal(statSync(marker, { throwIfNoEntry: false })?.isFile(), true, 'child acted after owner death');
    const reopened = openExisting(path);
    assert.equal(reopened.prepare('SELECT count(*) AS count FROM unresolved').get().count, 1);
    reopened.close();
    assert.equal(controlCommand(path, 'status'), 'not_quiesced');
  } finally {
    if (owner && owner.exitCode === null) { owner.kill('SIGKILL'); await output(owner).catch(() => {}); }
    rmSync(dir, { recursive: true, force: true });
  }
});

test('Node admission and Python pause serialize and drain before acknowledgment', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-pause-'));
  const path = join(dir, 'control.sqlite');
  try {
    initialize(path);
    assert.equal(controlCommand(path, 'status'), 'paused');
    controlCommand(path, 'resume');
    let started = false, finished = false;
    const effect = withAdmission(path, async () => {
      started = true;
      await delay(180);
      finished = true;
      return 'created';
    });
    while (!started) await delay(5);
    const pause = python(path, 'pause');
    const pauseResult = output(pause);
    await delay(60);
    assert.equal(finished, false, 'pause must wait while admitted work remains in flight');
    assert.equal(await effect, 'created');
    assert.equal(await pauseResult, 'not_quiesced');
    assert.equal(finished, true);
    assert.equal(controlCommand(path, 'status'), 'not_quiesced');
    let sends = 0;
    assert.equal(await withAdmission(path, async () => { sends++; }), 'held');
    assert.equal(sends, 0, 'no operation enters after durable pause');
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test('pause waits until terminal receipt outcome is durable', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-receipt-drain-'));
  const control = join(dir, 'control.sqlite');
  const receipts = new DatabaseSync(join(dir, 'receipts.sqlite'));
  try {
    initialize(control);
    controlCommand(control, 'resume');
    let updateStarted = false;
    receipts.function('receipt_delay', () => {
      updateStarted = true;
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 220);
    });
    receipts.exec(`CREATE TABLE receipts(id TEXT PRIMARY KEY, outcome TEXT NOT NULL, updated INTEGER NOT NULL) STRICT;
      CREATE TRIGGER delay_terminal BEFORE UPDATE ON receipts BEGIN SELECT receipt_delay(); END;`);
    const delivery = deliver(receipts, 'drain-case', async () => ({ outcome: 'created', source_item_id: 'satire:drain-case' }), control);
    while (!updateStarted) await delay(2);
    let pauseFinished = false;
    const pause = output(python(control, 'pause')).then(value => { pauseFinished = true; return value; });
    await delay(40);
    assert.equal(pauseFinished, false, 'pause cannot acknowledge before receipt terminal state');
    assert.equal(await delivery, 'created');
    assert.equal(await pause, 'paused');
    assert.equal(receipts.prepare('SELECT outcome FROM receipts WHERE id=?').get('drain-case').outcome, 'created');
  } finally { receipts.close(); rmSync(dir, { recursive: true, force: true }); }
});

test('receipt is durably uncertain before send and survives thrown send', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-receipt-'));
  const control = join(dir, 'control.sqlite');
  const receipts = new DatabaseSync(join(dir, 'receipts.sqlite'));
  try {
    initialize(control);
    controlCommand(control, 'resume');
    let sends = 0;
    assert.equal(await deliver(receipts, 'crash-case', async () => {
      sends++;
      throw new Error('simulated lost response');
    }, control), 'uncertain');
    assert.equal(sends, 1);
    assert.equal(receipts.prepare('SELECT outcome FROM receipts WHERE id=?').get('crash-case').outcome, 'uncertain');
    assert.equal(await deliver(receipts, 'crash-case', async () => { sends++; return { outcome: 'created', source_item_id: 'satire:crash-case' }; }, control), 'uncertain');
    assert.equal(sends, 1, 'uncertain receipt must not replay');
  } finally { receipts.close(); rmSync(dir, { recursive: true, force: true }); }
});