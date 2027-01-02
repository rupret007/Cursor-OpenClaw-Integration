import assert from 'node:assert/strict';
import test from 'node:test';
import { localReply } from '../../first-officer/segment1/continuity.mjs';

test('the displayed Central time follows both 2026 daylight saving transitions', () => {
  const expected = [
    ['2026-03-08T07:59:00Z', "It's 1:59 AM CST."],
    ['2026-03-08T08:00:00Z', "It's 3:00 AM CDT."],
    ['2026-11-01T06:30:00Z', "It's 1:30 AM CDT."],
    ['2026-11-01T07:30:00Z', "It's 1:30 AM CST."],
  ];
  for (const [utc, reply] of expected) {
    assert.equal(localReply('What time is it?', Date.parse(utc)), reply, utc);
  }
});
