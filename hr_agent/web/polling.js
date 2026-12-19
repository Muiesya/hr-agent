export function exponentialDelay(attempt, { baseMs = 500, maxMs = 5000 } = {}) {
  return Math.min(baseMs * 2 ** attempt, maxMs);
}

export function createBrowserLifecycle(win = globalThis.window, doc = globalThis.document) {
  return {
    isHidden: () => Boolean(doc?.hidden),
    onVisibilityChange(handler) {
      doc?.addEventListener("visibilitychange", handler);
      return () => doc?.removeEventListener("visibilitychange", handler);
    },
    onPageHide(handler) {
      win?.addEventListener("pagehide", handler);
      return () => win?.removeEventListener("pagehide", handler);
    },
    onPageShow(handler) {
      win?.addEventListener("pageshow", handler);
      return () => win?.removeEventListener("pageshow", handler);
    },
  };
}

function noopLifecycle() {
  return {
    isHidden: () => false,
    onVisibilityChange: () => () => {},
    onPageHide: () => () => {},
    onPageShow: () => () => {},
  };
}

export function createBackoffPoller({
  delays = null,
  baseMs = 500,
  maxMs = 5000,
  maxAttempts = delays ? delays.length : 30,
  getDelay = delays ? (attempt) => delays[attempt] : (attempt) => exponentialDelay(attempt, { baseMs, maxMs }),
  timeoutMs = 15000,
  abortOnHide = true,
  pauseOnPageHide = false,
  bindLifecycle = true,
  onStop = null,
  lifecycle = typeof globalThis.document !== "undefined" ? createBrowserLifecycle() : noopLifecycle(),
  setTimer = (...args) => globalThis.setTimeout(...args),
  clearTimer = (id) => globalThis.clearTimeout(id),
  createAbortController = () => new AbortController(),
  createTimeoutSignal = (ms) =>
    typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function"
      ? AbortSignal.timeout(ms)
      : null,
  combineSignals = (signals) =>
    typeof AbortSignal !== "undefined" && typeof AbortSignal.any === "function"
      ? AbortSignal.any(signals)
      : signals[0],
} = {}) {
  let runToken = 0;
  let active = false;
  let attempts = 0;
  let timer = null;
  let controller = null;
  let inactive = false;
  let currentStep = null;
  let currentIsValid = null;
  let currentOnTimeout = null;
  let currentOnError = null;

  function clearScheduled() {
    if (timer !== null) {
      clearTimer(timer);
      timer = null;
    }
  }

  function stop({ notify = true } = {}) {
    const wasActive = active;
    runToken += 1;
    active = false;
    clearScheduled();
    const activeController = controller;
    controller = null;
    activeController?.abort();
    currentStep = null;
    currentIsValid = null;
    currentOnTimeout = null;
    currentOnError = null;
    if (wasActive && notify) onStop?.();
  }

  function isCurrent(token) {
    return active && token === runToken && (!currentIsValid || currentIsValid());
  }

  function schedule(token) {
    clearScheduled();
    if (!isCurrent(token) || inactive || lifecycle.isHidden() || controller) return;
    if (attempts >= maxAttempts) {
      const onTimeout = currentOnTimeout;
      stop();
      onTimeout?.();
      return;
    }
    const delay = getDelay(attempts);
    timer = setTimer(() => {
      timer = null;
      return tick(token, true);
    }, delay);
  }

  async function tick(token, automatic) {
    if (!isCurrent(token)) return;
    if (automatic && (inactive || lifecycle.isHidden())) return;
    if (automatic) attempts += 1;
    const stepController = createAbortController();
    controller = stepController;
    const signals = [stepController.signal];
    if (timeoutMs > 0) {
      const timeoutSignal = createTimeoutSignal(timeoutMs);
      if (timeoutSignal) signals.push(timeoutSignal);
    }
    const signal = signals.length > 1 ? combineSignals(signals) : signals[0];
    const step = currentStep;
    const onError = currentOnError;
    let keepPolling = false;
    let failed = false;
    let stepError;
    try {
      keepPolling = Boolean(await step({
        attempt: attempts,
        automatic,
        signal,
        isCurrent: () => isCurrent(token),
      }));
    } catch (error) {
      failed = true;
      stepError = error;
    } finally {
      if (controller === stepController) controller = null;
    }
    if (failed) {
      if (isCurrent(token)) {
        stop();
        onError?.(stepError);
      }
      return;
    }
    if (!isCurrent(token)) return;
    if (keepPolling) {
      schedule(token);
    } else {
      stop();
    }
  }

  function start(step, { immediate = false, isValid = null, onTimeout = null, onError = null } = {}) {
    stop({ notify: false });
    const token = runToken;
    active = true;
    attempts = 0;
    currentStep = step;
    currentIsValid = isValid;
    currentOnTimeout = onTimeout;
    currentOnError = onError;
    if (!isCurrent(token)) {
      stop();
      return;
    }
    if (immediate) return tick(token, false);
    schedule(token);
  }

  function handleVisibilityChange() {
    clearScheduled();
    if (lifecycle.isHidden()) {
      if (abortOnHide) controller?.abort();
    } else if (active && !inactive) {
      schedule(runToken);
    }
  }

  function handlePageHide() {
    if (pauseOnPageHide) {
      inactive = true;
      clearScheduled();
    } else {
      stop();
    }
  }

  function handlePageShow() {
    if (pauseOnPageHide) inactive = false;
  }

  const unsubscribers = bindLifecycle
    ? [
      lifecycle.onVisibilityChange?.(handleVisibilityChange),
      lifecycle.onPageHide?.(handlePageHide),
      lifecycle.onPageShow?.(handlePageShow),
    ].filter(Boolean)
    : [];

  function dispose() {
    stop();
    while (unsubscribers.length) unsubscribers.pop()();
  }

  return {
    start,
    stop,
    dispose,
    handleVisibilityChange,
    handlePageHide,
    handlePageShow,
    isActive: () => active,
    getAttempts: () => attempts,
  };
}

export function createPollRegistry({
  lifecycle = typeof globalThis.document !== "undefined" ? createBrowserLifecycle() : noopLifecycle(),
  pollerOptions = {},
} = {}) {
  const channels = new Map();

  function stop(kind) {
    const channel = channels.get(kind);
    if (!channel) return;
    channels.delete(kind);
    channel.poller.stop();
  }

  function stopAll() {
    for (const kind of Array.from(channels.keys())) stop(kind);
  }

  function claim(kind, overrides = {}) {
    stop(kind);
    const entry = { poller: null };
    const isOwned = () => channels.get(kind) === entry;
    const poller = createBackoffPoller({
      ...pollerOptions,
      ...overrides,
      lifecycle,
      bindLifecycle: false,
      onStop: () => {
        if (isOwned()) channels.delete(kind);
        overrides.onStop?.();
      },
    });
    entry.poller = poller;
    channels.set(kind, entry);
    return {
      isOwned,
      start(step, { immediate = false, isValid = null, onTimeout = null, onError = null } = {}) {
        if (!isOwned()) return;
        return poller.start(step, {
          immediate,
          isValid: () => isOwned() && (!isValid || isValid()),
          onTimeout: () => {
            if (isOwned()) channels.delete(kind);
            onTimeout?.();
          },
          onError,
        });
      },
      stop() {
        if (isOwned()) stop(kind);
      },
    };
  }

  const unsubscribers = [
    lifecycle.onVisibilityChange?.(() => {
      for (const { poller } of channels.values()) poller.handleVisibilityChange();
    }),
    lifecycle.onPageHide?.(stopAll),
  ].filter(Boolean);

  function dispose() {
    stopAll();
    while (unsubscribers.length) unsubscribers.pop()();
  }

  return {
    claim,
    stop,
    stopAll,
    dispose,
    has: (kind) => channels.has(kind),
    size: () => channels.size,
  };
}
