// Offline-only acceptance adapter. Starts a real local Worker/D1, never a remote binding.
import { unstable_dev } from 'wrangler';
import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { createServer } from 'node:http';
import { constants, existsSync, openSync, fstatSync, readFileSync, closeSync, readdirSync, writeFileSync } from 'node:fs';
import { DatabaseSync } from 'node:sqlite';
import { setTimeout as delay } from 'node:timers/promises';
import { parseSatireIntent } from '../automation/discovery/satire.ts';
import { deliver } from './receipt.mjs';

const config = '/tmp/waagd-local.json';
const persist = '/state/d1';
const token = randomUUID();
writeFileSync(config, JSON.stringify({
  name: 'waagd-local-cycle', main: '/app/worker/index.ts', compatibility_date: '2026-10-12',
  workers_dev: false, assets: { directory: '/app/dist', binding: 'ASSETS', run_worker_first: ['/api', '/api/*'] },
  d1_databases: [{ binding: 'DB', database_name: 'waagd-local', remote: false,
    database_id: '00000000-0000-0000-0000-000000000000', migrations_dir: '/app/db/migrations' }],
  vars: { API_WRITE_TOKEN: token },
}), { mode: 0o600 });
execFileSync(process.execPath, ['node_modules/wrangler/bin/wrangler.js', 'd1', 'migrations', 'apply', 'DB',
  '--local', '--persist-to', persist, '--config', config], { stdio: ['ignore', 'ignore', 'inherit'] });
const worker = await unstable_dev('/app/worker/index.ts', {
  config, local: true, persist: true, persistTo: persist, ip: '127.0.0.1', port: 0,
  inspectorPort: 0, logLevel: 'error', envFiles: [],
  experimental: { disableExperimentalWarning: true, disableDevRegistry: true, watch: false },
});
const base = `http://127.0.0.1:${worker.port}`;
const db = new DatabaseSync('/state/receipts.sqlite');
createServer(async (req, res) => {
  try {
    if (req.method !== 'GET' || !req.url?.startsWith('/') || req.url.startsWith('//')) {
      res.writeHead(405).end(); return;
    }
    const target = new URL(base + req.url);
    if (target.origin !== base || target.pathname.startsWith('/embed/')) { res.writeHead(404).end(); return; }
    const r = await fetch(target, { redirect: 'error', signal: AbortSignal.timeout(5000) });
    res.writeHead(r.status, { 'content-type': r.headers.get('content-type') || 'application/octet-stream',
      'x-content-type-options': 'nosniff', 'cache-control': 'no-store' });
    res.end(Buffer.from(await r.arrayBuffer()));
  } catch { res.writeHead(502).end(); }
}).listen(8080, '0.0.0.0');
console.log('Local read-only Site ready');
for (;;) {
  for (const file of readdirSync('/out').filter(f => /^[a-f0-9]{64}\.json$/.test(f)).sort()) {
    if (!existsSync('/control') || existsSync('/control/PAUSE')) break;
    try {
      const fd = openSync('/out/' + file, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
      let value;
      try {
        const info = fstatSync(fd);
        if (!info.isFile() || info.size > 16384 || info.nlink !== 1) continue;
        value = JSON.parse(readFileSync(fd, 'utf8'));
      } finally { closeSync(fd); }
      const post = parseSatireIntent(value, new Date());
      if (file !== value.intent_id + '.json') continue;
      await deliver(db, value.intent_id, async () => {
        const response = await fetch(base + '/api/posts', {method: 'POST', redirect: 'error',
          signal: AbortSignal.timeout(10000), headers: { Authorization: `Bearer ${token}`,
          'Content-Type': 'application/json' }, body: JSON.stringify(post) });
        if (response.status === 429) return 'held';
        if (!response.ok) return 'uncertain';
        const body = await response.json();
        const data = body?.data;
        if (!body?.ok || data?.post?.source_item_id !== post.source_item_id || data.post.url !== post.url ||
            data.post.deleted_at !== null || data.post.title !== post.title || data.post.body !== post.body ||
            data.post.preview?.image_url !== post.preview.image_url) return 'uncertain';
        console.log('Local Site receipt:', data.outcome);
        return data.outcome;
      }, '/control/control.sqlite');
    } catch { console.warn('Invalid local intent held'); }
  }
  await delay(3000);
}
