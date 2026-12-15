(function () {
  const configEl = document.getElementById('timer-config');
  if (!configEl) return;
  const config = JSON.parse(configEl.textContent);

  const csrfToken = document.querySelector('[name=csrfmiddlewaretoken]')?.value || '';

  // DOM elements
  const displayEl = document.getElementById('timer-display');
  const modeLabelEl = document.getElementById('timer-mode-label');
  const ringEl = document.getElementById('timer-ring');
  const startBtn = document.getElementById('btn-start');
  const pauseBtn = document.getElementById('btn-pause');
  const resetBtn = document.getElementById('btn-reset');
  const skipBtn = document.getElementById('btn-skip');
  const modeTabs = document.querySelectorAll('.mode-tab');
  const cycleTextEl = document.getElementById('cycle-text');
  const cycleDotsEl = document.getElementById('cycle-dots');

  // Stats DOM
  const statTodayTime = document.getElementById('stat-today-time');
  const statSessions = document.getElementById('stat-sessions');
  const statWeeklyPct = document.getElementById('stat-weekly-pct');
  const sessionListEl = document.getElementById('session-history-list');

  // Settings Modal DOM
  const settingsModal = document.getElementById('timer-settings-modal');
  const openSettingsBtn = document.getElementById('btn-open-settings');
  const closeSettingsBtn = document.getElementById('btn-close-settings');
  const settingsForm = document.getElementById('timer-settings-form');

  const CIRCUMFERENCE = 2 * Math.PI * 120; // r=120
  if (ringEl) {
    ringEl.style.strokeDasharray = `${CIRCUMFERENCE}`;
  }

  let state = {
    mode: 'focus', // 'focus' | 'short_break' | 'long_break'
    isRunning: false,
    isPaused: false,
    totalSeconds: config.focusDuration * 60,
    remainingSeconds: config.focusDuration * 60,
    endTimestamp: null,
    intervalId: null,
    cycleCount: (config.todaySessionsCount % 4) + 1,
    completedInCycle: config.todaySessionsCount % 4,
  };

  function getSelectedTask() {
    const selected = document.querySelector('[data-task-selected="true"]');
    if (!selected) return { id: null, subject: '' };
    return {
      id: selected.dataset.taskId,
      subject: selected.dataset.taskSubject || selected.dataset.taskTitle || '',
    };
  }

  function getDurationForMode(mode) {
    if (mode === 'short_break') return config.shortBreakDuration * 60;
    if (mode === 'long_break') return config.longBreakDuration * 60;
    return config.focusDuration * 60;
  }

  function getModeLabel(mode) {
    if (mode === 'short_break') return 'SHORT BREAK';
    if (mode === 'long_break') return 'LONG BREAK';
    return 'FOCUS SESSION';
  }

  function formatTime(secs) {
    const s = Math.max(0, Math.ceil(secs));
    const mins = Math.floor(s / 60);
    const rem = s % 60;
    return `${String(mins).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
  }

  function playChime() {
    if (!config.soundEnabled) return;
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const notes = [523.25, 659.25, 783.99]; // C5 E5 G5
      notes.forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'sine';
        osc.frequency.setValueAtTime(freq, ctx.currentTime + idx * 0.14);
        gain.gain.setValueAtTime(0.18, ctx.currentTime + idx * 0.14);
        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + idx * 0.14 + 0.45);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(ctx.currentTime + idx * 0.14);
        osc.stop(ctx.currentTime + idx * 0.14 + 0.46);
      });
    } catch (e) {
      // AudioContext blocked or unsupported
    }
  }

  function renderCycle() {
    if (cycleTextEl) {
      cycleTextEl.textContent = `Cycle ${state.cycleCount} / 4`;
    }
    if (cycleDotsEl) {
      const dots = cycleDotsEl.querySelectorAll('span');
      dots.forEach((dot, idx) => {
        dot.className = idx < state.completedInCycle
          ? 'w-2.5 h-2.5 rounded-full bg-st-red'
          : 'w-2.5 h-2.5 rounded-full bg-st-border';
      });
    }
  }

  function renderTimer() {
    const formatted = formatTime(state.remainingSeconds);
    if (displayEl) displayEl.textContent = formatted;
    if (modeLabelEl) modeLabelEl.textContent = getModeLabel(state.mode);
    document.title = state.isRunning ? `${formatted} — ${getModeLabel(state.mode)} | Study Tracker` : 'Pomodoro Timer — Study Tracker';

    if (ringEl) {
      const progress = state.totalSeconds > 0 ? state.remainingSeconds / state.totalSeconds : 0;
      ringEl.style.strokeDashoffset = `${CIRCUMFERENCE * (1 - progress)}`;
      ringEl.style.stroke = state.mode === 'focus' ? '#E53935' : '#191918';
    }

    modeTabs.forEach((tab) => {
      const active = tab.dataset.mode === state.mode;
      tab.classList.toggle('bg-st-black', active);
      tab.classList.toggle('text-white', active);
      tab.classList.toggle('text-st-grey', !active);
    });

    if (state.isRunning) {
      startBtn.classList.add('hidden');
      pauseBtn.classList.remove('hidden');
      pauseBtn.textContent = 'Pause';
    } else if (state.isPaused) {
      startBtn.classList.add('hidden');
      pauseBtn.classList.remove('hidden');
      pauseBtn.textContent = 'Resume';
    } else {
      startBtn.classList.remove('hidden');
      pauseBtn.classList.add('hidden');
    }
  }

  async function syncLiveStatus(isActive) {
    const task = getSelectedTask();
    try {
      await fetch('/api/timer/status/', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken,
        },
        body: JSON.stringify({
          is_studying: isActive && state.mode === 'focus',
          is_break: isActive && (state.mode === 'short_break' || state.mode === 'long_break'),
          is_active: isActive,
          mode: state.mode,
          subject: task.subject,
        }),
      });
    } catch (e) {
      // Ignore transient network errors
    }
  }

  async function logSession(status) {
    const task = getSelectedTask();
    const plannedMinutes = Math.max(1, Math.round(state.totalSeconds / 60));
    const elapsedMinutes = Math.max(1, Math.round((state.totalSeconds - state.remainingSeconds) / 60));
    const durationMinutes = status === 'completed' ? plannedMinutes : elapsedMinutes;

    try {
      const res = await fetch('/api/timer/session/', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken,
        },
        body: JSON.stringify({
          session_type: state.mode,
          status: status,
          duration_minutes: durationMinutes,
          task_id: task.id,
          subject: task.subject,
        }),
      });
      const data = await res.json();
      if (data.ok) {
        if (statTodayTime) statTodayTime.textContent = data.today_hours_fmt;
        if (statSessions) statSessions.textContent = data.today_sessions_count;
        if (statWeeklyPct) statWeeklyPct.textContent = `${data.weekly_pct}%`;

        if (sessionListEl && data.session) {
          const emptyMsg = document.getElementById('session-empty-state');
          if (emptyMsg) emptyMsg.remove();
          const row = document.createElement('div');
          row.className = 'py-3 flex items-center justify-between gap-3 animate-fade-in';
          const badgeClass = data.session.status === 'Completed'
            ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
            : 'bg-st-bg text-st-grey border-st-border';
          row.innerHTML = `
            <div class="min-w-0">
              <p class="text-sm font-medium truncate">${data.session.session_type}${data.session.subject ? ` &middot; <span class="text-st-grey">${data.session.subject}</span>` : ''}</p>
              <p class="text-xs text-st-grey font-mono-num">${data.session.completed_at}</p>
            </div>
            <div class="flex items-center gap-2 shrink-0">
              <span class="font-mono-num text-sm font-semibold">${data.session.duration_minutes}m</span>
              <span class="text-[11px] font-mono-num px-2 py-0.5 rounded-full border ${badgeClass}">${data.session.status}</span>
            </div>
          `;
          sessionListEl.prepend(row);
        }
      }
    } catch (e) {
      console.error('Failed to log session', e);
    }
  }

  function stopInterval() {
    if (state.intervalId) {
      clearInterval(state.intervalId);
      state.intervalId = null;
    }
  }

  function tick() {
    if (!state.isRunning || !state.endTimestamp) return;
    const diffSeconds = Math.max(0, (state.endTimestamp - Date.now()) / 1000);
    state.remainingSeconds = diffSeconds;
    renderTimer();

    if (diffSeconds <= 0) {
      handleSessionComplete();
    }
  }

  async function handleSessionComplete() {
    stopInterval();
    state.isRunning = false;
    state.isPaused = false;
    state.endTimestamp = null;
    playChime();

    await logSession('completed');

    if (state.mode === 'focus') {
      state.completedInCycle = (state.completedInCycle + 1) % 4;
      const nextMode = state.completedInCycle === 0 ? 'long_break' : 'short_break';
      if (state.completedInCycle === 0) {
        state.cycleCount = 1;
      } else {
        state.cycleCount = state.completedInCycle + 1;
      }
      renderCycle();
      switchMode(nextMode, false);
      if (config.autoStartBreaks) {
        startTimer();
      }
    } else {
      switchMode('focus', false);
      if (config.autoStartFocus) {
        startTimer();
      }
    }
  }

  function startTimer() {
    if (state.isRunning) return;
    state.isRunning = true;
    state.isPaused = false;
    state.endTimestamp = Date.now() + state.remainingSeconds * 1000;
    stopInterval();
    state.intervalId = setInterval(tick, 250);
    syncLiveStatus(true);
    renderTimer();
  }

  function pauseOrResumeTimer() {
    if (state.isRunning) {
      stopInterval();
      state.remainingSeconds = Math.max(0, (state.endTimestamp - Date.now()) / 1000);
      state.isRunning = false;
      state.isPaused = true;
      state.endTimestamp = null;
      syncLiveStatus(false);
      renderTimer();
    } else if (state.isPaused) {
      startTimer();
    }
  }

  function resetTimer() {
    stopInterval();
    state.isRunning = false;
    state.isPaused = false;
    state.endTimestamp = null;
    state.totalSeconds = getDurationForMode(state.mode);
    state.remainingSeconds = state.totalSeconds;
    syncLiveStatus(false);
    renderTimer();
  }

  async function skipSession() {
    stopInterval();
    const wasActive = state.isRunning || state.isPaused;
    state.isRunning = false;
    state.isPaused = false;
    state.endTimestamp = null;

    if (wasActive) {
      await logSession('skipped');
    } else {
      syncLiveStatus(false);
    }

    if (state.mode === 'focus') {
      switchMode('short_break', false);
    } else {
      switchMode('focus', false);
    }
  }

  function switchMode(newMode, confirmReset = true) {
    if (confirmReset && (state.isRunning || state.isPaused)) {
      if (!window.confirm('A session is currently active. Switch mode and reset timer?')) {
        return;
      }
    }
    stopInterval();
    state.mode = newMode;
    state.isRunning = false;
    state.isPaused = false;
    state.endTimestamp = null;
    state.totalSeconds = getDurationForMode(newMode);
    state.remainingSeconds = state.totalSeconds;
    syncLiveStatus(false);
    renderTimer();
  }

  // Event Listeners
  startBtn?.addEventListener('click', startTimer);
  pauseBtn?.addEventListener('click', pauseOrResumeTimer);
  resetBtn?.addEventListener('click', resetTimer);
  skipBtn?.addEventListener('click', skipSession);

  modeTabs.forEach((tab) => {
    tab.addEventListener('click', () => switchMode(tab.dataset.mode, true));
  });

  // Tab visibility accuracy sync
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && state.isRunning) {
      tick();
    }
  });

  // Settings Modal
  openSettingsBtn?.addEventListener('click', () => settingsModal?.classList.remove('hidden'));
  closeSettingsBtn?.addEventListener('click', () => settingsModal?.classList.add('hidden'));

  settingsForm?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const formData = new FormData(settingsForm);
    const payload = {
      focus_duration: Number(formData.get('focus_duration')),
      short_break_duration: Number(formData.get('short_break_duration')),
      long_break_duration: Number(formData.get('long_break_duration')),
      sound_enabled: formData.get('sound_enabled') === 'on',
      auto_start_breaks: formData.get('auto_start_breaks') === 'on',
      auto_start_focus: formData.get('auto_start_focus') === 'on',
    };

    try {
      const res = await fetch('/api/timer/settings/', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken,
        },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (data.ok) {
        Object.assign(config, data);
        if (!state.isRunning && !state.isPaused) {
          state.totalSeconds = getDurationForMode(state.mode);
          state.remainingSeconds = state.totalSeconds;
          renderTimer();
        }
        settingsModal?.classList.add('hidden');
      }
    } catch (err) {
      console.error('Settings update failed', err);
    }
  });

  // Initial render
  renderCycle();
  renderTimer();
})();
