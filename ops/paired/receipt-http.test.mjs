import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { initialize, controlCommand } from './pause-control.mjs';
import { deliver } from './receipt.mjs';
import { postImporterIntent } from './importer-http.mjs';

test('actual HTTP adapter through deliver accepts only matching terminal evidence', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'waagd-receipt-http-'));
  const control = join(dir, 'control.sqlite');
  const db = new DatabaseSync(join(dir, 'receipts.sqlite'));
  initialize(control);
  controlCommand(control, 'resume');
  const post = { source_item_id: 'satire:http-intent', url: 'https://theonion.com/story', title: 'Title', body: 'Body', preview: { image_url: 'https://theonion.com/image.jpg' } };
  let responseBody;
  let requests = 0;
  const server = createServer((_req, res) => { requests++; res.writeHead(responseBody.status, { 'content-type': 'application/json' }); res.end(responseBody.raw ?? JSON.stringify(responseBody.body)); });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const base = `http://127.0.0.1:${server.address().port}`;
  try {
    const response = (outcome, identity = post.source_item_id) => ({ status: 200, body: { ok: true, data: { outcome, post: { ...post, source_item_id: identity, deleted_at: null } } } });
    responseBody = response('duplicate');
    assert.equal(await deliver(db, 'http-intent', () => postImporterIntent(base, 'test-token', post), control), 'duplicate');
    assert.equal(db.prepare('SELECT outcome FROM receipts WHERE id=?').get('http-intent').outcome, 'duplicate');
    const createdPost = { ...post, source_item_id: 'satire:http-created' };
    responseBody = response('created', createdPost.source_item_id);
    assert.equal(await deliver(db, 'http-created', () => postImporterIntent(base, 'test-token', createdPost), control), 'created');
    assert.equal(db.prepare('SELECT outcome FROM receipts WHERE id=?').get('http-created').outcome, 'created');
    for (const [id, body] of [
      ['mismatch-http', response('created', 'satire:other')],
      ['missing-id-http', response('created', null)],
      ['unknown-http', response('complete')],
      ['error-http', { status: 503, body: {} }],
      ['ambiguous-http', { status: 200, raw: '{invalid json' }],
    ]) {
      responseBody = body;
      const caseControl = join(dir, `${id}.sqlite`);
      initialize(caseControl);
      controlCommand(caseControl, 'resume');
      assert.equal(await deliver(db, id, () => postImporterIntent(base, 'test-token', post), caseControl), 'uncertain');
      assert.equal(db.prepare('SELECT outcome FROM receipts WHERE id=?').get(id).outcome, 'uncertain');
    }
    const before = requests;
    assert.equal(await deliver(db, 'mismatch-http', () => postImporterIntent(base, 'test-token', post), control), 'uncertain');
    assert.equal(requests, before);
  } finally {
    await new Promise(resolve => server.close(resolve));
    db.close();
    rmSync(dir, { recursive: true, force: true });
  }
});
