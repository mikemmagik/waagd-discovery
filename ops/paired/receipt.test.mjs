import { test } from 'node:test';
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { deliver } from './receipt.mjs';

test('lost receipt stays uncertain, created stays final, pause stops work', async () => {
  const db = new DatabaseSync(':memory:');
  let calls = 0;
  const send = async () => { calls++; throw Error('lost response'); };
  assert.equal(await deliver(db, 'first', send, true), 'held');
  assert.equal(calls, 0);
  assert.equal(await deliver(db, 'first', send, false), 'uncertain');
  assert.equal(await deliver(db, 'first', send, false), 'uncertain');
  assert.equal(calls, 1);
  assert.equal(await deliver(db, 'second', async () => 'created', false), 'created');
  assert.equal(await deliver(db, 'second', send, false), 'created');
  assert.equal(calls, 1);
});
