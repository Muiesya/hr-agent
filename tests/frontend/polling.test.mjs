import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { createBackoffPoller, createPollRegistry, exponentialDelay } from "../../hr_agent/web/polling.js";

function createFakeScheduler() {
  let nextId = 1;
  const pending = new Map();
  const recordedDelays = [];
  return {
    recordedDelays,
    setTimer(fn, delay) {
      const id = nextId++;
      recordedDelays.push(delay);
      pending.set(id, { fn, delay });
      return id;
    },
    clearTimer(id) {
      pending.delete(id);
    },
    pendingCount() {
      return pending.size;
    },
    async runNext() {
      const first = pending.entries().next();
      if (first.done) return false;
      const [id, entry] = first.value;
      pending.delete(id);
      await entry.fn();
      return true;
    },
  };
}

function createFakeLifecycle() {
  let hidden = false;
  const visHandlers = new Set();
  const hideHandlers = new Set();
  const showHandlers = new Set();
  return {
    lifecycle: {
      isHidden: () => hidden,
      onVisibilityChange: (fn) => {
        visHandlers.add(fn);
        return () => visHandlers.delete(fn);
      },
      onPageHide: (fn) => {
        hideHandlers.add(fn);
        return () => hideHandlers.delete(fn);
      },
      onPageShow: (fn) => {
        showHandlers.add(fn);
        return () => showHandlers.delete(fn);
      },
    },
    setHidden(value) {
      hidden = value;
      for (const fn of visHandlers) fn();
    },
    emitPageHide() {
      for (const fn of hideHandlers) fn();
    },
    emitPageShow() {
      for (const fn of showHandlers) fn();
    },
    listenerCounts() {
      return { vis: visHandlers.size, hide: hideHandlers.size, show: showHandlers.size };
    },
  };
}

describe("exponentialDelay", () => {
  it("doubles from 500ms and caps at 5000ms", () => {
    assert.deepEqual(
      [0, 1, 2, 3, 4, 5, 10].map((attempt) => exponentialDelay(attempt)),
      [500, 1000, 2000, 4000, 5000, 5000, 5000],
    );
  });
});

describe("createBackoffPoller", () => {
  it("follows exponential backoff and triggers onTimeout at maxAttempts (30)", async () => {
    const scheduler = createFakeScheduler();
    const { lifecycle } = createFakeLifecycle();
    let ticks = 0;
    let timedOut = 0;
    const poller = createBackoffPoller({
      baseMs: 500,
      maxMs: 5000,
      maxAttempts: 30,
      timeoutMs: 0,
      lifecycle,
      setTimer: scheduler.setTimer,
      clearTimer: scheduler.clearTimer,
    });

    poller.start(async () => {
      ticks += 1;
      return true;
    }, { onTimeout: () => { timedOut += 1; } });

    while (await scheduler.runNext()) {
      // drain until maxAttempts stops polling
    }

    assert.equal(ticks, 30);
    assert.equal(timedOut, 1);
    assert.equal(poller.isActive(), false);
    assert.equal(scheduler.recordedDelays.length, 30);
    assert.deepEqual(scheduler.recordedDelays.slice(0, 6), [500, 1000, 2000, 4000, 5000, 5000]);
    poller.dispose();
  });

  it("supports fixed delay schedules with immediate execution (apply.js pattern)", async () => {
    const scheduler = createFakeScheduler();
    const fake = createFakeLifecycle();
    const calls = [];
    const poller = createBackoffPoller({
      delays: [1000, 2000, 3000, 5000, 5000],
      timeoutMs: 0,
      abortOnHide: false,
      pauseOnPageHide: true,
      lifecycle: fake.lifecycle,
      setTimer: scheduler.setTimer,
      clearTimer: scheduler.clearTimer,
    });

    await poller.start(async ({ attempt, automatic }) => {
      calls.push({ attempt, automatic });
      return true;
    }, { immediate: true });

    assert.deepEqual(calls, [{ attempt: 0, automatic: false }]);
    while (await scheduler.runNext()) {
      // drain all 5 automatic retries
    }
    assert.equal(calls.length, 6);
    assert.deepEqual(scheduler.recordedDelays, [1000, 2000, 3000, 5000, 5000]);
    assert.equal(poller.isActive(), false);
    poller.dispose();
  });

  it("pauses on visibility hidden, aborts in-flight tick, and resumes when visible", async () => {
    const scheduler = createFakeScheduler();
    const fake = createFakeLifecycle();
    let aborted = 0;
    let releaseFirst;
    let attemptCount = 0;
    const poller = createBackoffPoller({
      timeoutMs: 0,
      abortOnHide: true,
      lifecycle: fake.lifecycle,
      setTimer: scheduler.setTimer,
      clearTimer: scheduler.clearTimer,
    });

    poller.start(async ({ signal }) => {
      attemptCount += 1;
      if (attemptCount === 1) {
        signal.addEventListener("abort", () => { aborted += 1; });
        await new Promise((resolve) => { releaseFirst = resolve; });
        return true;
      }
      return false;
    });

    const firstTickPromise = scheduler.runNext();
    fake.setHidden(true);
    assert.equal(aborted, 1);
    releaseFirst();
    await firstTickPromise;
    assert.equal(scheduler.pendingCount(), 0);

    fake.setHidden(false);
    assert.equal(scheduler.pendingCount(), 1);
    await scheduler.runNext();
    assert.equal(attemptCount, 2);
    assert.equal(poller.isActive(), false);
    poller.dispose();
  });

  it("drops stale responses when stopped or restarted and cleans up on pagehide/dispose", async () => {
    const scheduler = createFakeScheduler();
    const fake = createFakeLifecycle();
    let resolveInFlight;
    const observedCurrent = [];
    const poller = createBackoffPoller({
      timeoutMs: 0,
      lifecycle: fake.lifecycle,
      setTimer: scheduler.setTimer,
      clearTimer: scheduler.clearTimer,
    });

    poller.start(async ({ isCurrent }) => {
      await new Promise((resolve) => { resolveInFlight = resolve; });
      observedCurrent.push(isCurrent());
      return true;
    });

    const inFlight = scheduler.runNext();
    fake.emitPageHide();
    assert.equal(poller.isActive(), false);
    assert.equal(scheduler.pendingCount(), 0);
    resolveInFlight();
    await inFlight;
    assert.deepEqual(observedCurrent, [false]);
    assert.equal(scheduler.pendingCount(), 0);

    poller.dispose();
    assert.deepEqual(fake.listenerCounts(), { vis: 0, hide: 0, show: 0 });
  });

  it("stops cleanly on synchronous or asynchronous step errors and never resurrects on visibilitychange", async () => {
    const scheduler = createFakeScheduler();
    const fake = createFakeLifecycle();
    const errors = [];
    const poller = createBackoffPoller({
      timeoutMs: 0,
      lifecycle: fake.lifecycle,
      setTimer: scheduler.setTimer,
      clearTimer: scheduler.clearTimer,
    });

    // Scheduled synchronous throw
    poller.start(() => {
      throw new Error("sync boom");
    }, { onError: (error) => errors.push(error.message) });
    await scheduler.runNext();
    assert.equal(poller.isActive(), false);
    assert.equal(scheduler.pendingCount(), 0);
    assert.deepEqual(errors, ["sync boom"]);
    fake.setHidden(true);
    fake.setHidden(false);
    assert.equal(scheduler.pendingCount(), 0);
    assert.equal(poller.isActive(), false);

    // Scheduled asynchronous rejection
    poller.start(async () => {
      await Promise.resolve();
      throw new Error("async boom");
    }, { onError: (error) => errors.push(error.message) });
    await scheduler.runNext();
    assert.equal(poller.isActive(), false);
    assert.equal(scheduler.pendingCount(), 0);
    assert.deepEqual(errors, ["sync boom", "async boom"]);
    fake.setHidden(true);
    fake.setHidden(false);
    assert.equal(scheduler.pendingCount(), 0);

    // Immediate rejection
    await poller.start(async () => {
      throw new Error("immediate boom");
    }, { immediate: true, onError: (error) => errors.push(error.message) });
    assert.equal(poller.isActive(), false);
    assert.equal(scheduler.pendingCount(), 0);
    assert.deepEqual(errors, ["sync boom", "async boom", "immediate boom"]);
    poller.dispose();
  });

  it("pauses on pagehide and resumes after pageshow when pauseOnPageHide is enabled", async () => {
    const scheduler = createFakeScheduler();
    const fake = createFakeLifecycle();
    let ticks = 0;
    const poller = createBackoffPoller({
      delays: [1000, 2000],
      timeoutMs: 0,
      abortOnHide: false,
      pauseOnPageHide: true,
      lifecycle: fake.lifecycle,
      setTimer: scheduler.setTimer,
      clearTimer: scheduler.clearTimer,
    });

    await poller.start(async () => {
      ticks += 1;
      return true;
    }, { immediate: true });
    assert.equal(ticks, 1);
    assert.equal(scheduler.pendingCount(), 1);

    fake.emitPageHide();
    assert.equal(scheduler.pendingCount(), 0);
    assert.equal(poller.isActive(), true);
    fake.setHidden(false);
    assert.equal(scheduler.pendingCount(), 0);

    fake.emitPageShow();
    fake.setHidden(false);
    assert.equal(scheduler.pendingCount(), 1);
    await scheduler.runNext();
    assert.equal(ticks, 2);
    poller.dispose();
  });

  it("combines abort controller signal with timeout signal when timeoutMs > 0", async () => {
    const scheduler = createFakeScheduler();
    const fake = createFakeLifecycle();
    const timeoutController = new AbortController();
    let requestedTimeoutMs = null;
    let combinedCount = 0;
    let receivedSignal = null;
    const poller = createBackoffPoller({
      timeoutMs: 15000,
      lifecycle: fake.lifecycle,
      setTimer: scheduler.setTimer,
      clearTimer: scheduler.clearTimer,
      createTimeoutSignal: (ms) => {
        requestedTimeoutMs = ms;
        return timeoutController.signal;
      },
      combineSignals: (signals) => {
        combinedCount = signals.length;
        return AbortSignal.any(signals);
      },
    });

    poller.start(async ({ signal }) => {
      receivedSignal = signal;
      return false;
    });
    await scheduler.runNext();
    assert.equal(requestedTimeoutMs, 15000);
    assert.equal(combinedCount, 2);
    assert.equal(receivedSignal.aborted, false);
    timeoutController.abort();
    assert.equal(receivedSignal.aborted, true);
    poller.dispose();
  });
});

describe("createPollRegistry", () => {
  it("supersedes earlier claims of the same channel and stops all channels on pagehide", async () => {
    const scheduler = createFakeScheduler();
    const fake = createFakeLifecycle();
    const registry = createPollRegistry({
      lifecycle: fake.lifecycle,
      pollerOptions: {
        timeoutMs: 0,
        setTimer: scheduler.setTimer,
        clearTimer: scheduler.clearTimer,
      },
    });

    const first = registry.claim("简历");
    const second = registry.claim("简历");
    assert.equal(first.isOwned(), false);
    assert.equal(second.isOwned(), true);

    let firstRan = false;
    first.start(async () => { firstRan = true; return false; });
    assert.equal(scheduler.pendingCount(), 0);

    let secondRuns = 0;
    second.start(async () => { secondRuns += 1; return true; });
    const evalChannel = registry.claim("评估");
    evalChannel.start(async () => true);
    assert.equal(scheduler.pendingCount(), 2);
    assert.equal(registry.size(), 2);

    fake.emitPageHide();
    assert.equal(scheduler.pendingCount(), 0);
    assert.equal(registry.size(), 0);
    assert.equal(firstRan, false);
    assert.equal(secondRuns, 0);

    registry.dispose();
    assert.deepEqual(fake.listenerCounts(), { vis: 0, hide: 0, show: 0 });
  });

  it("removes channels on normal stop or error and broadcasts visibilitychange to all active channels", async () => {
    const scheduler = createFakeScheduler();
    const fake = createFakeLifecycle();
    const registry = createPollRegistry({
      lifecycle: fake.lifecycle,
      pollerOptions: {
        timeoutMs: 0,
        setTimer: scheduler.setTimer,
        clearTimer: scheduler.clearTimer,
      },
    });

    const doneChannel = registry.claim("评估");
    doneChannel.start(async () => false);
    assert.equal(registry.has("评估"), true);
    await scheduler.runNext();
    assert.equal(registry.has("评估"), false);
    assert.equal(registry.size(), 0);

    const errChannel = registry.claim("简历");
    const seenErrors = [];
    errChannel.start(async () => { throw new Error("poll failed"); }, {
      onError: (err) => seenErrors.push(err.message),
    });
    await scheduler.runNext();
    assert.deepEqual(seenErrors, ["poll failed"]);
    assert.equal(registry.has("简历"), false);
    assert.equal(registry.size(), 0);

    const chA = registry.claim("简历");
    const chB = registry.claim("评估");
    chA.start(async () => true);
    chB.start(async () => true);
    assert.equal(scheduler.pendingCount(), 2);

    fake.setHidden(true);
    assert.equal(scheduler.pendingCount(), 0);
    fake.setHidden(false);
    assert.equal(scheduler.pendingCount(), 2);

    registry.dispose();
    assert.equal(registry.size(), 0);
  });
});
