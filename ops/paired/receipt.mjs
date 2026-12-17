// A crash between the local HTTP write and acknowledgement must never trigger a resend.
export async function deliver(db, id, send, paused) {
  if (paused) return 'held';
  db.exec(`CREATE TABLE IF NOT EXISTS receipts (
    id TEXT PRIMARY KEY, outcome TEXT NOT NULL, updated INTEGER NOT NULL
  ) STRICT`);
  const claim = db.prepare(`INSERT INTO receipts VALUES (?, 'uncertain', unixepoch())
    ON CONFLICT(id) DO NOTHING`).run(id);
  if (!claim.changes) return db.prepare('SELECT outcome FROM receipts WHERE id=?').get(id).outcome;
  let outcome;
  try { outcome = await send(); } catch { return 'uncertain'; }
  if (!['created', 'duplicate', 'held'].includes(outcome)) return 'uncertain';
  db.prepare('UPDATE receipts SET outcome=?, updated=unixepoch() WHERE id=?').run(outcome, id);
  return outcome;
}
