// Run only in an ephemeral network-disabled container with the actual OpenClaw SDK.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { networkInterfaces } from 'node:os';
assert.ok(Object.values(networkInterfaces()).flat().every(n => n.internal));
globalThis.fetch = () => { throw Error('Network forbidden in this check'); };
Object.assign(process.env, {
  WAAGD_API_ORIGIN: 'https://waagd-staging.waagd.workers.dev',
  WAAGD_TELEGRAM_INGRESS_ENVIRONMENT: 'staging',
  WAAGD_STATE_DIR: '/tmp/isolated-state',
  WAAGD_TELEGRAM_ALLOWED_IDS: '123',
  WAAGD_API_WRITE_TOKEN: randomUUID(),
});
const {default: plugin} = await import('./automation/openclaw/telegram-ingress.ts');
const hooks = new Map();
plugin.register({on: (name, fn) => hooks.set(name, fn)});
assert.deepEqual([...hooks.keys()].sort(), ['before_dispatch', 'message_received']);
const event = {channel:'telegram',isGroup:false,senderId:'123',messageId:'456',content:'/help'};
assert.equal(await hooks.get('before_dispatch')({...event, senderId:'321'}), undefined);
hooks.get('message_received')({senderId:'123',messageId:'456',media:[]},{channelId:'telegram'});
const reply = await hooks.get('before_dispatch')(event);
assert.equal(reply.handled,true);
assert.match(reply.text,/\/pause auto/);
console.log('PASS: SDK import, two hooks, non-owner ignored, owner /help handled; no network');
