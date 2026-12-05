// Window arithmetic, follow logic and the re-query throttle of the streaming
// components and LogViewer (renderer/src/editors/streaming/scroll.ts).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  FOLLOW_SLACK_PX,
  Throttle,
  covers,
  formatLogTime,
  missesTail,
  nearBottom,
  queryWindow,
  tailScrollTop,
  visibleRows,
  wantedRows,
} from '../../renderer/src/editors/streaming/scroll.ts';

test('nearBottom: within 24 px of the bottom follows, farther does not', () => {
  assert.equal(FOLLOW_SLACK_PX, 24);
  // scrollHeight 1000, view 200: bottom is scrollTop 800
  assert.equal(nearBottom(800, 200, 1000), true);
  assert.equal(nearBottom(776, 200, 1000), true);
  assert.equal(nearBottom(775, 200, 1000), false);
  assert.equal(nearBottom(0, 200, 150), true, 'content shorter than the view');
  assert.equal(nearBottom(0, 200, 1000), false);
});

test('visibleRows: rows in view plus overscan, clamped to the total', () => {
  // rows of 20 px, view 100 px: 5 rows visible
  assert.deepEqual(visibleRows(0, 100, 20, 1000, 3), { first: 0, last: 8 });
  assert.deepEqual(visibleRows(200, 100, 20, 1000, 3), { first: 7, last: 18 });
  assert.deepEqual(visibleRows(210, 100, 20, 1000, 0), { first: 10, last: 16 }, 'a partly visible row counts');
  assert.deepEqual(visibleRows(19_900, 100, 20, 1000, 3), { first: 992, last: 1000 });
  assert.deepEqual(visibleRows(0, 100, 20, 0, 3), { first: 0, last: 0 });
  assert.deepEqual(visibleRows(50_000, 100, 20, 10, 3), { first: 7, last: 10 }, 'scrolled past a shrunk total');
  assert.deepEqual(visibleRows(0, 0, 20, 100, 2), { first: 0, last: 2 }, 'unmeasured view');
  // the DOM holds a bounded number of rows whatever the total
  for (const total of [10, 1000, 100_000, 1_000_000]) {
    const r = visibleRows(total * 10, 400, 22, total, 10);
    assert.ok(r.last - r.first <= Math.ceil(400 / 22) + 1 + 20, `total ${total}: ${r.last - r.first} rows`);
  }
});

test('queryWindow caps count at 500; covers checks the cache', () => {
  assert.deepEqual(queryWindow(10, 40), { start: 10, count: 30 });
  assert.deepEqual(queryWindow(0, 10_000), { start: 0, count: 500 });
  assert.deepEqual(queryWindow(5, 5), { start: 5, count: 0 });
  assert.deepEqual(queryWindow(-3, 4), { start: 0, count: 7 });
  assert.equal(covers(null, 0, 1), false);
  assert.equal(covers({ start: 10, count: 30 }, 10, 40), true);
  assert.equal(covers({ start: 10, count: 30 }, 9, 20), false);
  assert.equal(covers({ start: 10, count: 30 }, 30, 41), false);
});

test('following asks for the tail and detects when it moved; else the rows in view', () => {
  const view = { first: 100, last: 140 };
  assert.deepEqual(wantedRows(false, 5000, view, 40), view);
  assert.deepEqual(wantedRows(true, 5000, view, 40), { first: 4960, last: 5040 });
  assert.deepEqual(wantedRows(true, 10, view, 40), { first: 0, last: 80 });
  // the answer reaches the tail exactly: done
  assert.equal(missesTail(4960, 45, 5005), false);
  // more rows than asked for arrived since: query again
  assert.equal(missesTail(4960, 80, 5100), true);
  // the expected total was too high (records dropped, a filter): start past the end
  assert.equal(missesTail(4960, 0, 300), true);
  assert.equal(missesTail(0, 0, 0), false);
  assert.equal(tailScrollTop(1000, 22, 400), 22_000 - 400);
  assert.equal(tailScrollTop(5, 22, 400), 0);
});

test('Throttle runs at once, then at most once per interval with a trailing run', () => {
  let now = 0;
  const timers: { fn: () => void; at: number }[] = [];
  let runs = 0;
  const t = new Throttle(() => runs++, 100, {
    now: () => now,
    setTimer: (fn, ms) => {
      const x = { fn, at: now + ms };
      timers.push(x);
      return x;
    },
    clearTimer: (x) => timers.splice(timers.indexOf(x as never), 1),
  });
  t.call();
  assert.equal(runs, 1, 'leading run');
  now = 10;
  t.call();
  t.call();
  t.call();
  assert.equal(runs, 1);
  assert.equal(timers.length, 1, 'one trailing run scheduled for many calls');
  assert.equal(timers[0].at, 100);
  now = 100;
  timers.shift()!.fn();
  assert.equal(runs, 2, 'trailing run');
  now = 150;
  t.call();
  assert.equal(runs, 2);
  assert.equal(timers[0].at, 200, 'next run 100 ms after the last');
  t.cancel();
  assert.equal(timers.length, 0);
  now = 400;
  t.call();
  assert.equal(runs, 3, 'after a quiet interval the call runs at once');
});

test('formatLogTime shows the time of day with milliseconds', () => {
  assert.equal(formatLogTime('2026-12-06T09:05:07.042Z', true), '09:05:07.042');
  assert.equal(formatLogTime('not a time', true), '');
  assert.match(formatLogTime('2026-12-06T09:05:07.042Z'), /^\d\d:\d\d:\d\d\.042$/);
});
