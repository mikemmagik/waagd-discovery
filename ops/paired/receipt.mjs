// A crash between the local HTTP write and acknowledgement must never trigger a resend.
import { withAdmission } from './pause-control.mjs';

export async function deliver(db, id, send, controlPath) {
  db.exec(`CREATE TABLE IF NOT EXISTS receipts (
    id TEXT PRIMARY KEY, outcome TEXT NOT NULL, updated INTEGER NOT NULL
  ) STRICT`);
  const claim = db.prepare(`INSERT INTO receipts VALUES (?, 'uncertain', unixepoch())
    ON CONFLICT(id) DO NOTHING`).run(id);
  if (!claim.changes) return db.prepare('SELECT outcome FROM receipts WHERE id=?').get(id).outcome;
  let outcome;
  try {
    outcome = await withAdmission(controlPath, async () => {
      let result;
      try { result = await send(); } catch { result = 'uncertain'; }
      if (!['created', 'duplicate'].includes(result)) result = 'uncertain';
      db.prepare('UPDATE receipts SET outcome=?, updated=unixepoch() WHERE id=?').run(result, id);
      return result;
    });
  } catch { return 'uncertain'; }
  if (outcome === 'held') {
    db.prepare("UPDATE receipts SET outcome='held', updated=unixepoch() WHERE id=?").run(id);
    return 'held';
  }
  return outcome;
}
