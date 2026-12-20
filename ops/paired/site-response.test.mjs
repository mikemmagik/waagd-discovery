import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { importerEvidence } from './site-response.mjs';

const post = { source_item_id: 'satire:abc', url: 'https://theonion.com/story', title: 'Title', body: 'Summary', preview: { image_url: 'https://theonion.com/image.jpg' } };
const response = (outcome = 'created', source_item_id = post.source_item_id) => ({
  ok: true, data: { outcome, post: { ...post, source_item_id, deleted_at: null } },
});

test('actual local HTTP response adapter accepts only exact created and duplicate identity evidence', async () => {
  let payload;
  const server = createServer((_req, res) => { res.writeHead(200, { 'content-type': 'application/json' }); res.end(JSON.stringify(payload)); });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  try {
    const url = `http://127.0.0.1:${server.address().port}`;
    for (const outcome of ['created', 'duplicate']) {
      payload = response(outcome);
      assert.deepEqual(importerEvidence(await (await fetch(url)).json(), post), { outcome, source_item_id: post.source_item_id });
    }
    for (const invalid of [
      response('conflict'), response('mystery'), response('created', 'satire:other'),
      { ok: true, data: { outcome: 'created', post: { ...post, source_item_id: undefined, deleted_at: null } } },
      { ok: false, data: response().data },
      { ok: true, data: { outcome: 'duplicate', post: { ...post, url: 'https://elsewhere.test/', deleted_at: null } } },
    ]) {
      payload = invalid;
      assert.equal(importerEvidence(await (await fetch(url)).json(), post), null);
    }
  } finally { await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve())); }
});
