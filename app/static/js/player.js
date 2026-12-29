(() => {
  "use strict";

  const config = JSON.parse(document.getElementById("player-config").textContent);
  const TICK_INTERVAL_MS = 1000;
  const FLUSH_INTERVAL_MS = 10000;
  const MAX_TRACKED_RATE = 2;
  const RATE_TOLERANCE = 1.15;
  const JITTER_SECONDS = 1;
  const MIN_SEGMENT_SECONDS = 0.2;
  const MERGE_GAP_SECONDS = 1;

  const ui = {
    coverageText: document.querySelector("[data-coverage-text]"),
    segmentsFill: document.querySelector("[data-segments-fill]"),
    statusChip: document.querySelector("[data-status-chip]"),
    completeButton: document.querySelector("[data-complete-button]"),
    resetButton: document.querySelector("[data-reset-button]"),
    nextButton: document.querySelector("[data-next-button]"),
    goalPill: document.querySelector("[data-goal-pill]"),
    goalText: document.querySelector("[data-goal-text]"),
    debtPill: document.querySelector("[data-debt-pill]"),
    debtText: document.querySelector("[data-debt-text]"),
    endedOverlay: document.querySelector("[data-ended-overlay]"),
    replayButton: document.querySelector("[data-replay]"),
  };

  let state = config.state;
  let player = null;

  const mergeSegments = (segments) => {
    const sorted = segments.map(([start, end]) => [start, end]).sort((a, b) => a[0] - b[0]);
    const merged = [];
    for (const [start, end] of sorted) {
      const last = merged[merged.length - 1];
      if (last && start <= last[1] + MERGE_GAP_SECONDS) last[1] = Math.max(last[1], end);
      else merged.push([start, end]);
    }
    return merged;
  };

  const coveredSeconds = (segments) => segments.reduce((sum, [start, end]) => sum + (end - start), 0);
  const roundTenth = (value) => Math.round(value * 10) / 10;
  const SPEEDS = [1, 1.1, 1.2, 1.3, 1.4, 1.5];
  const savedRate = roundTenth(Number(config.playbackRate));

  let playbackRate = SPEEDS.includes(savedRate) ? savedRate : 1;
  // YouTube on iPhone reports 1x when a lesson opens or ends. Keep the saved
  // speed until the player has actually played at it, and ignore resets while paused.
  let rateLockUntil = 0;
  let hasMatchedSavedRate = false;
  let hasForcedPlaybackRate = false;
  let rateNudgeTimer = 0;
  let isNudgingRate = false;

  const lockPlaybackRate = () => {
    rateLockUntil = performance.now() + 2500;
  };

  const markSpeed = (rate) => {
    document.querySelectorAll("[data-rate]").forEach((button) => {
      const isActive = roundTenth(Number(button.dataset.rate)) === rate;
      button.classList.toggle("is-active", isActive);
      button.setAttribute("aria-pressed", String(isActive));
    });
  };

  const persistPlaybackRate = (rate) => {
    fetch("/api/playback-rate", {
      method: "PUT",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ playback_rate: rate }),
    }).catch(() => window.App.toast("Не вдалося зберегти швидкість", "error"));
  };

  const enforcePlaybackRate = () => {
    if (isNudgingRate) return;
    if (!player || typeof player.setPlaybackRate !== "function" || typeof player.getPlaybackRate !== "function") {
      return;
    }
    if (roundTenth(player.getPlaybackRate()) !== playbackRate) {
      player.setPlaybackRate(playbackRate);
    }
  };

  const scheduleRateEnforce = () => {
    [0, 250, 700, 1400, 2200, 3500].forEach((delay) => setTimeout(enforcePlaybackRate, delay));
  };

  // YouTube can show 1.3x while the video still plays at 1.0x. A real change
  // appears only after the rate leaves the saved value and comes back.
  const forcePlaybackRate = () => {
    if (!player || typeof player.setPlaybackRate !== "function") return;
    lockPlaybackRate();
    window.clearTimeout(rateNudgeTimer);
    if (playbackRate === 1) {
      isNudgingRate = false;
      player.setPlaybackRate(1);
      return;
    }
    isNudgingRate = true;
    player.setPlaybackRate(1);
    rateNudgeTimer = window.setTimeout(() => {
      isNudgingRate = false;
      if (!player || typeof player.setPlaybackRate !== "function") return;
      player.setPlaybackRate(playbackRate);
      lockPlaybackRate();
    }, 200);
  };

  const applyPlaybackRate = (rate, { persist = false } = {}) => {
    const nextRate = roundTenth(rate);
    if (nextRate !== playbackRate) hasMatchedSavedRate = false;
    playbackRate = nextRate;
    markSpeed(playbackRate);
    lockPlaybackRate();
    window.clearTimeout(rateNudgeTimer);
    isNudgingRate = false;
    if (player && typeof player.setPlaybackRate === "function") {
      player.setPlaybackRate(playbackRate);
    }
    if (persist) persistPlaybackRate(playbackRate);
  };

  /** Records only stretches that were really played: media time may not outrun wall-clock time. */
  class WatchTracker {
    constructor() {
      this.pendingSegments = [];
      this.openSegment = null;
      this.lastMediaTime = null;
      this.lastWallTime = null;
    }

    startSampling(mediaTime) {
      this.lastMediaTime = mediaTime;
      this.lastWallTime = performance.now();
    }

    sample(mediaTime, playbackRate) {
      const wallTime = performance.now();
      if (this.lastMediaTime === null) {
        this.startSampling(mediaTime);
        return;
      }
      const mediaDelta = mediaTime - this.lastMediaTime;
      const wallDelta = (wallTime - this.lastWallTime) / 1000;
      const effectiveRate = Math.min(Math.max(playbackRate || 1, 1), MAX_TRACKED_RATE);
      const maxPlausibleDelta = wallDelta * effectiveRate * RATE_TOLERANCE + JITTER_SECONDS;

      if (mediaDelta > 0 && mediaDelta <= maxPlausibleDelta) {
        const isContinuation = this.openSegment && Math.abs(this.openSegment[1] - this.lastMediaTime) < 0.01;
        if (isContinuation) {
          this.openSegment[1] = mediaTime;
        } else {
          this.closeSegment();
          this.openSegment = [this.lastMediaTime, mediaTime];
        }
      } else if (mediaDelta !== 0) {
        this.closeSegment();
      }
      this.lastMediaTime = mediaTime;
      this.lastWallTime = wallTime;
    }

    stopSampling() {
      this.closeSegment();
      this.lastMediaTime = null;
      this.lastWallTime = null;
    }

    closeSegment() {
      if (this.openSegment && this.openSegment[1] - this.openSegment[0] >= MIN_SEGMENT_SECONDS) {
        this.pendingSegments.push(this.openSegment);
      }
      this.openSegment = null;
    }

    snapshot() {
      const segments = [...this.pendingSegments];
      if (this.openSegment) segments.push([...this.openSegment]);
      return { segments, closedCount: this.pendingSegments.length };
    }

    acknowledge(closedCount) {
      this.pendingSegments.splice(0, closedCount);
    }

    reset() {
      this.pendingSegments = [];
      this.openSegment = null;
    }
  }

  const tracker = new WatchTracker();

  const getDuration = () => state.duration || (player && player.getDuration()) || 0;
  const isPlaying = () => player && player.getPlayerState() === YT.PlayerState.PLAYING;

  /**
   * YouTube enables captions from the viewer's account as soon as the player starts.
   * Force the track off for a few seconds, then leave the CC button alone.
   */
  let hasGuardedPlaybackCaptions = false;
  let captionGuardUntil = 0;

  const disableCaptions = () => {
    if (performance.now() > captionGuardUntil) return;
    if (!player || typeof player.getOptions !== "function") return;
    const modules = player.getOptions();
    if (!modules?.includes("captions")) return;
    const activeTrack = player.getOption("captions", "track");
    if (activeTrack && Object.keys(activeTrack).length > 0) {
      player.setOption("captions", "track", {});
    }
  };

  const guardCaptions = () => {
    captionGuardUntil = performance.now() + 3000;
    [0, 400, 1200, 2500].forEach((delay) => setTimeout(disableCaptions, delay));
  };

  const renderProgress = () => {
    const duration = getDuration();
    const local = tracker.snapshot().segments;
    const merged = mergeSegments([...state.segments, ...local]).map(([start, end]) => [
      Math.max(0, start),
      duration ? Math.min(end, duration) : end,
    ]);
    const ratio = duration ? Math.min(coveredSeconds(merged) / duration, 1) : 0;
    ui.coverageText.textContent = String(Math.round(ratio * 100));
    if (!duration) return;
    ui.segmentsFill.replaceChildren(
      ...merged.map(([start, end]) => {
        const element = document.createElement("span");
        element.style.left = `${(start / duration) * 100}%`;
        element.style.width = `${((end - start) / duration) * 100}%`;
        return element;
      }),
    );
  };

  const renderState = () => {
    const isCompleted = state.is_completed;
    ui.completeButton.hidden = isCompleted;
    ui.resetButton.hidden = !isCompleted;
    ui.statusChip.classList.toggle("chip--success", isCompleted);
    ui.statusChip.textContent = isCompleted
      ? state.completion_method === "manual" ? "✓ Відмічено вручну" : "✓ Зараховано"
      : "Відстежується";
    if (ui.nextButton) {
      ui.nextButton.classList.toggle("button--primary", isCompleted);
      ui.nextButton.classList.toggle("button--ghost", !isCompleted);
    }
    ui.goalText.textContent = `${state.today_completed}/${state.today_target}`;
    ui.goalPill.classList.toggle("is-done", state.is_goal_reached);
    if (ui.debtPill && ui.debtText) {
      ui.debtPill.hidden = !state.debt;
      ui.debtText.textContent = String(state.debt || 0);
    }
    renderProgress();
  };

  const applyState = (nextState) => {
    const wasCompleted = state.is_completed;
    const wasGoalReached = state.is_goal_reached;
    state = nextState;
    renderState();
    if (!wasGoalReached && state.is_goal_reached) {
      const goalMessage = state.debt
        ? `Ціль на сьогодні досягнуто. Борг: ${state.debt}`
        : "Ціль на сьогодні досягнуто! Можна відпочити";
      window.App.toast(goalMessage, "success", 6000);
    } else if (!wasCompleted && state.is_completed) {
      window.App.toast(`Урок зараховано · сьогодні ${state.today_completed}/${state.today_target}`, "success");
    }
  };

  const sendJson = async (url, method, body, { keepalive = false } = {}) => {
    const response = await fetch(url, {
      method,
      keepalive,
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (response.status === 401) {
      window.location.href = `/login?next=${encodeURIComponent(location.pathname)}`;
      throw new Error("Not authenticated");
    }
    if (!response.ok) throw new Error(`Request failed: ${response.status}`);
    return response.json();
  };

  let isFlushing = false;
  let lastSentPosition = config.startAt;

  const flush = async ({ keepalive = false } = {}) => {
    if (!player || isFlushing || typeof player.getCurrentTime !== "function") return;
    const { segments, closedCount } = tracker.snapshot();
    const position = player.getCurrentTime() || 0;
    const hasMovedPlayhead = Math.abs(position - lastSentPosition) > 5;
    if (!segments.length && !hasMovedPlayhead) return;

    isFlushing = true;
    try {
      const payload = {
        segments: segments.map(([start, end]) => [roundTenth(start), roundTenth(end)]),
        position: roundTenth(position),
        duration: player.getDuration() || null,
      };
      const nextState = await sendJson(config.progressUrl, "POST", payload, { keepalive });
      tracker.acknowledge(closedCount);
      lastSentPosition = position;
      if (nextState.is_report_rejected) {
        window.App.toast("Частину перегляду не зараховано: сервер не підтвердив реальний час", "error");
      }
      applyState(nextState);
    } catch (error) {
      console.warn("Progress flush failed, will retry", error);
    } finally {
      isFlushing = false;
    }
  };

  const handleStateChange = (event) => {
    const { PLAYING, ENDED } = YT.PlayerState;
    if (event.data === PLAYING) {
      ui.endedOverlay.hidden = true;
      tracker.startSampling(player.getCurrentTime());
      return;
    }
    if (tracker.lastMediaTime !== null) {
      tracker.sample(player.getCurrentTime(), player.getPlaybackRate());
    }
    tracker.stopSampling();
    renderProgress();
    if (event.data === ENDED) ui.endedOverlay.hidden = false;
    flush();
  };

  const tick = () => {
    if (!isPlaying()) return;
    enforcePlaybackRate();
    tracker.sample(player.getCurrentTime(), player.getPlaybackRate());
    renderProgress();
  };

  const setCompletion = async (method) => {
    const button = method === "PUT" ? ui.completeButton : ui.resetButton;
    button.disabled = true;
    try {
      await flush();
      const nextState = await sendJson(config.completionUrl, method);
      if (method === "DELETE") tracker.reset();
      applyState(nextState);
    } catch (error) {
      window.App.toast("Не вдалося зберегти. Перевірте зʼєднання", "error");
    } finally {
      button.disabled = false;
    }
  };

  ui.completeButton.addEventListener("click", () => setCompletion("PUT"));
  ui.resetButton.addEventListener("click", () => {
    if (confirm("Скасувати відмітку? Прогрес перегляду цього уроку буде скинуто.")) setCompletion("DELETE");
  });
  ui.replayButton.addEventListener("click", () => {
    ui.endedOverlay.hidden = true;
    player.seekTo(0, true);
    player.playVideo();
  });

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") flush({ keepalive: true });
  });
  window.addEventListener("pagehide", () => flush({ keepalive: true }));

  const isTextEntry = (element) => {
    if (!(element instanceof Element)) return false;
    const tag = element.tagName;
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || element.isContentEditable;
  };

  const togglePlayback = () => {
    if (!player || typeof player.getPlayerState !== "function" || !window.YT?.PlayerState) return;
    let state;
    try {
      state = player.getPlayerState();
    } catch {
      return;
    }
    const { PLAYING, BUFFERING } = YT.PlayerState;
    if (state === PLAYING || state === BUFFERING) player.pauseVideo();
    else player.playVideo();
  };

  const onSpace = (event) => {
    if (event.code !== "Space" || event.altKey || event.ctrlKey || event.metaKey) return;
    if (isTextEntry(event.target)) return;
    event.preventDefault();
    if (event.type === "keydown" && !event.repeat) togglePlayback();
  };
  document.addEventListener("keydown", onSpace);
  document.addEventListener("keyup", onSpace);

  const isControl = (element) => {
    if (!(element instanceof Element)) return false;
    return isTextEntry(element) || Boolean(element.closest("button, a, summary"));
  };

  const fullscreenElement = () => document.fullscreenElement || document.webkitFullscreenElement || null;

  const toggleFullscreen = () => {
    const frame = document.querySelector(".player-frame");
    if (!frame) return;
    const active = fullscreenElement();
    const exit = document.exitFullscreen || document.webkitExitFullscreen;
    const enter = frame.requestFullscreen || frame.webkitRequestFullscreen;
    const action = active ? exit?.call(document) : enter?.call(frame);
    if (action && typeof action.catch === "function") action.catch(() => {});
  };

  const onEnter = (event) => {
    if (event.code !== "Enter" || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (isControl(event.target)) return;
    event.preventDefault();
    if (!event.repeat) toggleFullscreen();
  };
  document.addEventListener("keydown", onEnter);

  window.onYouTubeIframeAPIReady = () => {
    player = new YT.Player("player", {
      videoId: config.youtubeId,
      playerVars: {
        autoplay: 0,
        playsinline: 1,
        rel: 0,
        cc_load_policy: 0,
        iv_load_policy: 3,
        start: Math.floor(config.startAt),
        origin: window.location.origin,
      },
      events: {
        onReady: () => {
          guardCaptions();
          applyPlaybackRate(playbackRate);
          scheduleRateEnforce();
          renderState();
          setInterval(tick, TICK_INTERVAL_MS);
          setInterval(flush, FLUSH_INTERVAL_MS);
        },
        onPlaybackRateChange: (event) => {
          const tenths = Math.round(event.data * 10);
          const isExactTenth = Math.abs(event.data * 10 - tenths) <= 0.05;
          if (!isExactTenth || !SPEEDS.includes(tenths / 10)) return;
          if (tenths === Math.round(playbackRate * 10)) {
            hasMatchedSavedRate = true;
            return;
          }
          const isPlayingNow = player.getPlayerState() === YT.PlayerState.PLAYING;
          if (!isPlayingNow || !hasMatchedSavedRate || performance.now() < rateLockUntil) {
            enforcePlaybackRate();
            return;
          }
          applyPlaybackRate(tenths / 10, { persist: true });
        },
        onApiChange: disableCaptions,
        onStateChange: (event) => {
          if (event.data === YT.PlayerState.PLAYING) {
            lockPlaybackRate();
            if (!hasForcedPlaybackRate) {
              hasForcedPlaybackRate = true;
              forcePlaybackRate();
            } else {
              scheduleRateEnforce();
            }
            if (roundTenth(player.getPlaybackRate()) === playbackRate) hasMatchedSavedRate = true;
            if (!hasGuardedPlaybackCaptions) {
              hasGuardedPlaybackCaptions = true;
              guardCaptions();
            }
          }
          handleStateChange(event);
        },
      },
    });
  };

  document.querySelectorAll("[data-rate]").forEach((button) => {
    button.addEventListener("click", () => applyPlaybackRate(Number(button.dataset.rate), { persist: true }));
  });
  markSpeed(playbackRate);

  renderState();
  const apiScript = document.createElement("script");
  apiScript.src = "https://www.youtube.com/iframe_api";
  document.head.append(apiScript);
})();
