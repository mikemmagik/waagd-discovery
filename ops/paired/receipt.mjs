// A crash between the local HTTP write and acknowledgement must never trigger a resend.
import { withImporterAdmission } from './pause-control.mjs';

export async function deliver(db, id, send, controlPath, admissionOptions) {
  db.exec(`CREATE TABLE IF NOT EXISTS receipts (
    id TEXT PRIMARY KEY, outcome TEXT NOT NULL, updated INTEGER NOT NULL
  ) STRICT`);
  db.exec('BEGIN IMMEDIATE');
  try {
    const existing = db.prepare('SELECT outcome FROM receipts WHERE id=?').get(id);
    if (existing && existing.outcome !== 'held') { db.exec('COMMIT'); return existing.outcome; }
    if (existing) db.prepare("UPDATE receipts SET outcome='uncertain', updated=unixepoch() WHERE id=? AND outcome='held'").run(id);
    else db.prepare("INSERT INTO receipts VALUES (?, 'uncertain', unixepoch())").run(id);
    db.exec('COMMIT');
  } catch (error) { try { db.exec('ROLLBACK'); } catch {} throw error; }
  try {
    const result = await withImporterAdmission(controlPath, id, db, send, admissionOptions?.afterMarkerCommit);
    if (result === 'held') {
      db.exec('BEGIN IMMEDIATE');
      try {
        db.prepare("UPDATE receipts SET outcome='held', updated=unixepoch() WHERE id=? AND outcome='uncertain'").run(id);
        db.exec('COMMIT');
      } catch (error) { try { db.exec('ROLLBACK'); } catch {} throw error; }
    }
    return result;
  } catch { return 'uncertain'; }
}
