import { DatabaseSync } from 'node:sqlite';
import { randomUUID } from 'node:crypto';

import { constants, openSync, closeSync, fstatSync, lstatSync, statSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const SCHEMA = "CREATE TABLE control (id INTEGER PRIMARY KEY CHECK(id=1), format TEXT NOT NULL CHECK(format='waagd-pause-v1'), paused INTEGER NOT NULL CHECK(paused IN (0,1))) STRICT";
const PENDING_SCHEMA = "CREATE TABLE unresolved (id TEXT PRIMARY KEY, state TEXT NOT NULL CHECK(state='uncertain')) STRICT";

export function openExisting(path, afterDescriptorValidation = () => {}) {
  const fd = openSync(path, constants.O_RDWR | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const descriptor = fstatSync(fd);
    if (!descriptor.isFile()) throw new Error('control authority is not a regular file');
    afterDescriptorValidation();
    const db = new DatabaseSync(`${pathToFileURL(path).href}?mode=rw`, { enableForeignKeyConstraints: true, timeout: 5000 });
    try {
      const current = lstatSync(path);
      const opened = statSync(path);
      if (current.isSymbolicLink() || !current.isFile() || descriptor.dev !== opened.dev || descriptor.ino !== opened.ino) {
        throw new Error('control authority changed while opening');
      }
      return db;
    } catch (error) {
      db.close();
      throw error;
    }
  } finally { closeSync(fd); }
}

function validate(db) {
  if (db.prepare('PRAGMA integrity_check').get().integrity_check !== 'ok') throw new Error('invalid control integrity');
  const schema = db.prepare("SELECT sql FROM sqlite_master WHERE type='table' AND name='control'").get();
  if (!schema || schema.sql !== SCHEMA) throw new Error('unsupported control schema');
  const pendingSchema = db.prepare("SELECT sql FROM sqlite_master WHERE type='table' AND name='unresolved'").get();
  if (!pendingSchema || pendingSchema.sql !== PENDING_SCHEMA) throw new Error('unsupported uncertainty schema');
  const rows = db.prepare('SELECT id, format, paused FROM control').all();
  if (rows.length !== 1 || rows[0].id !== 1 || rows[0].format !== 'waagd-pause-v1' || ![0, 1].includes(rows[0].paused)) throw new Error('invalid control identity/state');
  return rows[0];
}

export function initialize(path) {
  const fd = openSync(path, constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL, 0o600);
  closeSync(fd);
  const db = new DatabaseSync(path);
  try { db.exec(SCHEMA); db.exec(PENDING_SCHEMA); db.prepare("INSERT INTO control VALUES (1,'waagd-pause-v1',1)").run(); }
  catch (error) { db.close(); throw error; }
  db.close();
}

export function controlCommand(path, action) {
  const db = openExisting(path);
  try {
    db.exec('BEGIN IMMEDIATE');
    const row = validate(db);
    const unresolved = db.prepare('SELECT count(*) AS count FROM unresolved').get().count > 0;
    if (action === 'pause') db.prepare('UPDATE control SET paused=1 WHERE id=1').run();
    else if (action === 'resume' && unresolved) { db.exec('ROLLBACK'); return 'not_quiesced'; }
    else if (action === 'resume') db.prepare('UPDATE control SET paused=0 WHERE id=1').run();
    const state = action === 'status' ? row.paused : action === 'pause' ? 1 : 0;
    db.exec('COMMIT');
    if (unresolved) return 'not_quiesced';
    return state ? 'paused' : 'active';
  } catch (error) { try { db.exec('ROLLBACK'); } catch {} throw error; }
  finally { db.close(); }
}

// Latch before spawning an effectful child. Deliberately no clear operation exists.
export function recordUnresolved(path) {
  const db = openExisting(path);
  const id = randomUUID();
  try {
    db.exec('BEGIN IMMEDIATE');
    if (validate(db).paused || db.prepare('SELECT 1 FROM unresolved LIMIT 1').get()) {
      db.exec('ROLLBACK');
      return null;
    }
    db.prepare("INSERT INTO unresolved(id,state) VALUES (?,'uncertain')").run(id);
    db.exec('COMMIT');
    return id;
  } catch (error) { try { db.exec('ROLLBACK'); } catch {} throw error; }
  finally { db.close(); }
}

// Importer-only completion path: caller supplies its durable receipt commit.
// Identity and outcome are checked here, then only this admission's marker is removed.
export async function withImporterAdmission(path, intentId, receiptDb, effect, afterMarkerCommit = () => {}) {
  const db = openExisting(path);
  const id = randomUUID();
  try {
    db.exec('BEGIN IMMEDIATE');
    if (validate(db).paused || db.prepare('SELECT 1 FROM unresolved LIMIT 1').get()) {
      db.exec('ROLLBACK');
      return 'held';
    }
    db.prepare("INSERT INTO unresolved(id,state) VALUES (?,'uncertain')").run(id);
    db.exec('COMMIT');
    // Optional deterministic test barrier: cannot alter evidence or clear the latch.
    await afterMarkerCommit();
    db.exec('BEGIN IMMEDIATE');
    if (validate(db).paused) {
      db.prepare('DELETE FROM unresolved WHERE id=?').run(id);
      db.exec('COMMIT');
      return 'held';
    }
    const response = await effect();
    const outcome = response?.outcome;
    if (!['created', 'duplicate'].includes(outcome) ||
        response.source_item_id !== `satire:${intentId}`) return 'uncertain';
    // Only a strictly identity-bound terminal response can finalize this receipt.
    // The receipt transaction commits independently before our own marker is released.
    receiptDb.exec('BEGIN IMMEDIATE');
    try {
      const updated = receiptDb.prepare("UPDATE receipts SET outcome=?, updated=unixepoch() WHERE id=? AND outcome='uncertain'").run(outcome, intentId);
      if (updated.changes !== 1) throw new Error('terminal receipt claim changed');
      receiptDb.exec('COMMIT');
    } catch (error) { try { receiptDb.exec('ROLLBACK'); } catch {} throw error; }
    if (db.prepare('DELETE FROM unresolved WHERE id=?').run(id).changes !== 1) return 'uncertain';
    db.exec('COMMIT');
    return outcome;
  } catch (error) { try { db.exec('ROLLBACK'); } catch {} throw error; }
  finally { db.close(); }
}

// Must be called at the effect boundary. The SQLite write lock is the shared
// admission/pause serialization point and remains held through the effect.
export async function withAdmission(path, effect) {
  const db = openExisting(path);
  const id = crypto.randomUUID();
  try {
    db.exec('BEGIN IMMEDIATE');
    if (validate(db).paused || db.prepare('SELECT 1 FROM unresolved LIMIT 1').get()) {
      db.exec('ROLLBACK');
      return 'held';
    }
    db.prepare("INSERT INTO unresolved(id,state) VALUES (?,'uncertain')").run(id);
    db.exec('COMMIT');
    db.exec('BEGIN IMMEDIATE');
    if (validate(db).paused) {
      db.prepare('DELETE FROM unresolved WHERE id=?').run(id);
      db.exec('COMMIT');
      return 'held';
    }
    // A callback return cannot prove descendants or remote work have ended.
    // Keep the independently committed uncertainty record until evidence exists.
    return await effect();
  } catch (error) { try { db.exec('ROLLBACK'); } catch {} throw error; }
  finally { db.close(); }
}