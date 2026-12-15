(function () {
  const stateEl = document.getElementById('room-initial-state');
  const endpointsEl = document.getElementById('room-endpoints');
  if (!stateEl || !endpointsEl) return;

  let data = JSON.parse(stateEl.textContent);
  const endpoints = JSON.parse(endpointsEl.textContent);
  const csrfToken = document.querySelector('[name=csrfmiddlewaretoken]')?.value || '';

  const ringEl = document.getElementById('room-timer-ring');
  const displayEl = document.getElementById('room-timer-display');
  const modeLabelEl = document.getElementById('room-mode-label');
  const roundLabelEl = document.getElementById('room-round-label');
  const controlsWrap = document.getElementById('room-controls-wrap');
  const guestSyncBadge = document.getElementById('room-guest-sync-badge');
  const startBtn = document.getElementById('btn-room-start');
  const pauseBtn = document.getElementById('btn-room-pause');
  const resetBtn = document.getElementById('btn-room-reset');
  const completeBtn = document.getElementById('btn-room-complete');
  const modeTabs = document.querySelectorAll('.room-mode-tab');
  const scopeTabs = document.querySelectorAll('[data-timer-scope]');

  const membersListEl = document.getElementById('room-members-list');
  const onlineCountEl = document.getElementById('room-online-count');
  const messagesListEl = document.getElementById('room-messages-list');
  const taskForm = document.getElementById('room-task-form');
  const taskInput = document.getElementById('room-task-input');
  const chatForm = document.getElementById('room-chat-form');
  const chatInput = document.getElementById('room-chat-input');
  const copyLinkBtn = document.getElementById('btn-copy-room-link');

  const CIRCUMFERENCE = 2 * Math.PI * 120;
  if (ringEl) {
    ringEl.style.strokeDasharray = `${CIRCUMFERENCE}`;
  }

  let activeScope = data.room.timer_style === 'individual' ? 'individual' : 'synced';
  let syncedRemaining = data.room.remaining_seconds;
  let myTimerSeconds = data.my_timer ? data.my_timer.timer_seconds : 25 * 60;
  let lastMessageId = 0;
  let loggedRounds = new Set();

  function formatTime(secs) {
    const s = Math.max(0, Math.floor(secs));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const rem = s % 60;
    if (h > 0) {
      return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
    }
    return `${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
  }

  function formatHMS(secs) {
    const s = Math.max(0, Math.floor(secs));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const rem = s % 60;
    return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
  }

  function modeLabel(mode) {
    if (mode === 'short_break') return 'SHORT BREAK';
    if (mode === 'long_break') return 'LONG BREAK';
    if (mode === 'stopwatch') return 'STOPWATCH (YPT)';
    return 'FOCUS SESSION';
  }

  function playChime() {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      [523.25, 659.25, 783.99].forEach((freq, idx) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'sine';
        osc.frequency.setValueAtTime(freq, ctx.currentTime + idx * 0.14);
        gain.gain.setValueAtTime(0.16, ctx.currentTime + idx * 0.14);
        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + idx * 0.14 + 0.45);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(ctx.currentTime + idx * 0.14);
        osc.stop(ctx.currentTime + idx * 0.14 + 0.46);
      });
    } catch (e) {
      // AudioContext unsupported or blocked
    }
  }

  function renderScopeTabs() {
    scopeTabs.forEach((btn) => {
      const isSelected = btn.dataset.timerScope === activeScope;
      btn.classList.toggle('bg-st-black', isSelected);
      btn.classList.toggle('text-white', isSelected);
      btn.classList.toggle('text-st-grey', !isSelected);
    });
  }

  function renderTimer() {
    renderScopeTabs();
    const r = data.room;
    const my = data.my_timer || {};
    const usingPersonal = activeScope === 'individual';

    const currentMode = usingPersonal ? (my.timer_mode || 'focus') : r.timer_mode;
    const currentStatus = usingPersonal ? (my.timer_status || 'idle') : r.timer_status;
    const displaySecs = usingPersonal ? myTimerSeconds : syncedRemaining;
    const totalSecs = usingPersonal ? Math.max(1, my.total_seconds || 1500) : Math.max(1, r.total_seconds);

    if (displayEl) displayEl.textContent = formatTime(displaySecs);
    if (modeLabelEl) modeLabelEl.textContent = modeLabel(currentMode);
    if (roundLabelEl) {
      const statusText = currentStatus.charAt(0).toUpperCase() + currentStatus.slice(1);
      roundLabelEl.textContent = usingPersonal
        ? `My Personal Timer · ${statusText}`
        : `Round #${r.round_number} · ${statusText}`;
    }

    if (ringEl) {
      if (usingPersonal && currentMode === 'stopwatch') {
        ringEl.style.strokeDashoffset = '0';
        ringEl.style.stroke = '#E53935';
      } else {
        const progress = Math.max(0, Math.min(1, displaySecs / totalSecs));
        ringEl.style.strokeDashoffset = `${CIRCUMFERENCE * (1 - progress)}`;
        ringEl.style.stroke = currentMode === 'focus' ? '#E53935' : '#191918';
      }
    }

    const canControl = usingPersonal || r.is_host;
    modeTabs.forEach((tab) => {
      if (tab.dataset.roomMode === 'stopwatch') {
        tab.classList.toggle('hidden', !usingPersonal);
      }
      const active = tab.dataset.roomMode === currentMode;
      tab.classList.toggle('bg-st-black', active);
      tab.classList.toggle('text-white', active);
      tab.classList.toggle('text-st-grey', !active);
      tab.disabled = !canControl;
      tab.classList.toggle('cursor-default', !canControl);
    });

    if (controlsWrap && guestSyncBadge) {
      controlsWrap.classList.toggle('hidden', !canControl);
      guestSyncBadge.classList.toggle('hidden', canControl);
    }

    if (startBtn && pauseBtn) {
      if (currentStatus === 'running') {
        startBtn.classList.add('hidden');
        pauseBtn.classList.remove('hidden');
      } else {
        startBtn.classList.remove('hidden');
        pauseBtn.classList.add('hidden');
        startBtn.textContent = currentStatus === 'paused' ? 'Resume' : 'Start Timer';
      }
    }

    if (completeBtn) {
      const showComplete = usingPersonal && (currentStatus === 'running' || currentStatus === 'paused') && myTimerSeconds > 0;
      completeBtn.classList.toggle('hidden', !showComplete);
    }

    document.title = `${formatTime(displaySecs)} — ${r.name}`;
  }

  function computeMemberLiveSecs(m) {
    return m.member_timer_seconds || 0;
  }

  function renderMembers(members) {
    if (!membersListEl) return;
    membersListEl.innerHTML = '';
    let onlineCount = 0;

    members.forEach((m) => {
      if (m.is_online) onlineCount += 1;

      const card = document.createElement('div');
      card.className = 'p-3 rounded-xl border border-st-border bg-white flex items-center justify-between gap-3';
      if (m.live_status === 'studying') {
        card.classList.add('border-emerald-500/60', 'bg-emerald-50/15');
      }

      const left = document.createElement('div');
      left.className = 'flex items-center gap-3 min-w-0';

      const avatarWrap = document.createElement('div');
      avatarWrap.className = 'relative shrink-0';

      const avatar = document.createElement('span');
      avatar.className = 'w-9 h-9 rounded-full bg-st-black text-white font-mono-num text-xs font-semibold flex items-center justify-center';
      avatar.textContent = m.initials;

      const dot = document.createElement('span');
      let dotColor = 'bg-zinc-400';
      if (m.live_status === 'studying') dotColor = 'bg-emerald-500 animate-pulse';
      else if (m.live_status === 'break') dotColor = 'bg-amber-400';
      else if (m.is_online) dotColor = 'bg-sky-500';
      dot.className = `absolute -bottom-0.5 -right-0.5 w-3 h-3 rounded-full border-2 border-white ${dotColor}`;

      avatarWrap.appendChild(avatar);
      avatarWrap.appendChild(dot);

      const info = document.createElement('div');
      info.className = 'min-w-0';

      const nameRow = document.createElement('div');
      nameRow.className = 'flex items-center gap-1.5';

      const nameEl = document.createElement('p');
      nameEl.className = 'text-sm font-semibold truncate';
      nameEl.textContent = m.display_name;
      nameRow.appendChild(nameEl);

      if (m.is_host) {
        const badge = document.createElement('span');
        badge.className = 'font-mono-num text-[10px] uppercase px-1.5 py-0.5 rounded bg-st-bg border border-st-border text-st-grey';
        badge.textContent = 'Host';
        nameRow.appendChild(badge);
      }

      const subEl = document.createElement('p');
      subEl.className = 'text-xs text-st-grey truncate';
      let statusLabel = m.is_online ? 'Online' : 'Offline';
      if (m.live_status === 'studying') statusLabel = 'Studying';
      else if (m.live_status === 'break') statusLabel = 'On Break';
      subEl.textContent = m.current_task ? `${statusLabel} · ${m.current_task}` : `${statusLabel} · @${m.username}`;

      info.appendChild(nameRow);
      info.appendChild(subEl);
      left.appendChild(avatarWrap);
      left.appendChild(info);

      const right = document.createElement('div');
      right.className = 'text-right shrink-0';

      const clockEl = document.createElement('p');
      clockEl.className = 'font-mono-num text-xs font-bold text-st-black';
      clockEl.dataset.memberClock = String(m.user_id);
      if (m.member_timer_status === 'running') {
        clockEl.textContent = formatHMS(computeMemberLiveSecs(m));
      } else {
        clockEl.textContent = m.live_status === 'studying' ? 'LIVE' : `${m.today_minutes}m`;
      }

      const minsEl = document.createElement('p');
      minsEl.className = 'font-mono-num text-[10px] text-st-grey';
      minsEl.textContent = `${m.today_minutes}m today`;

      right.appendChild(clockEl);
      right.appendChild(minsEl);

      card.appendChild(left);
      card.appendChild(right);
      membersListEl.appendChild(card);
    });

    if (onlineCountEl) {
      onlineCountEl.textContent = `${onlineCount} online · ${members.length} total`;
    }
  }

  function appendMessages(msgs) {
    if (!messagesListEl || !msgs.length) return;
    let added = false;
    msgs.forEach((msg) => {
      if (msg.id <= lastMessageId) return;
      lastMessageId = msg.id;
      added = true;

      const row = document.createElement('div');
      if (msg.message_type === 'system') {
        row.className = 'text-[11px] font-mono-num text-st-grey py-1 px-2 rounded-lg bg-st-bg/70';
        row.textContent = `${msg.created_at} · ${msg.content}`;
      } else {
        row.className = 'p-2.5 rounded-xl border border-st-border bg-white text-xs space-y-0.5';
        const header = document.createElement('div');
        header.className = 'flex items-center justify-between gap-2';

        const sender = document.createElement('span');
        sender.className = 'font-semibold text-st-black';
        sender.textContent = msg.sender_name;

        const time = document.createElement('span');
        time.className = 'font-mono-num text-[10px] text-st-grey';
        time.textContent = msg.created_at;

        const body = document.createElement('p');
        body.className = msg.message_type === 'reaction' ? 'text-sm font-medium' : 'text-st-black';
        body.textContent = msg.content;

        header.appendChild(sender);
        header.appendChild(time);
        row.appendChild(header);
        row.appendChild(body);
      }
      messagesListEl.appendChild(row);
    });
    if (added) {
      messagesListEl.scrollTop = messagesListEl.scrollHeight;
    }
  }

  async function postJson(url, body) {
    const res = await fetch(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': csrfToken,
      },
      body: JSON.stringify(body),
    });
    return res.json();
  }

  async function maybeLogCompletedRound() {
    const r = data.room;
    if (!r.needs_session_log) return;
    if (loggedRounds.has(r.last_completed_round)) return;
    loggedRounds.add(r.last_completed_round);
    playChime();
    try {
      await postJson(endpoints.completeUrl, {});
    } catch (e) {
      loggedRounds.delete(r.last_completed_round);
    }
  }

  function applyState(nextData, isInitial) {
    if (nextData.closed) {
      window.location.href = endpoints.roomsUrl;
      return;
    }
    if (!nextData.ok) return;
    data = nextData;
    syncedRemaining = data.room.remaining_seconds;
    if (data.my_timer) {
      myTimerSeconds = data.my_timer.timer_seconds;
    }
    renderTimer();
    renderMembers(data.members || []);
    appendMessages(data.messages || []);
    if (!isInitial) {
      maybeLogCompletedRound();
    } else if (data.room.needs_session_log) {
      maybeLogCompletedRound();
    }
  }

  async function pollState() {
    try {
      const res = await fetch(`${endpoints.stateUrl}?after_id=${lastMessageId}`, {
        headers: { 'Accept': 'application/json' },
      });
      if (!res.ok) return;
      const nextData = await res.json();
      applyState(nextData, false);
    } catch (e) {
      // Ignore transient failures
    }
  }

  // Smooth 1-second local tick for both active display and member clocks
  setInterval(() => {
    let needsRender = false;
    if (data.room.timer_status === 'running' && syncedRemaining > 0) {
      syncedRemaining -= 1;
      if (activeScope === 'synced') needsRender = true;
      if (syncedRemaining === 0) pollState();
    }

    const my = data.my_timer;
    if (my && my.timer_status === 'running') {
      if (my.timer_mode === 'stopwatch') {
        myTimerSeconds += 1;
        if (activeScope === 'individual') needsRender = true;
      } else if (myTimerSeconds > 0) {
        myTimerSeconds -= 1;
        if (activeScope === 'individual') needsRender = true;
        if (myTimerSeconds === 0) {
          playChime();
          pollState();
        }
      }
    }

    if (needsRender) {
      renderTimer();
    }

    // Update running member clocks in the right sidebar
    (data.members || []).forEach((m) => {
      if (m.member_timer_status !== 'running') return;
      if (m.member_timer_mode === 'stopwatch') {
        m.member_timer_seconds = (m.member_timer_seconds || 0) + 1;
      } else if (m.member_timer_seconds > 0) {
        m.member_timer_seconds = Math.max(0, m.member_timer_seconds - 1);
      }
      const el = document.querySelector(`[data-member-clock="${m.user_id}"]`);
      if (el) {
        el.textContent = formatHMS(m.member_timer_seconds);
      }
    });
  }, 1000);

  setInterval(pollState, 3500);

  // Scope switcher (only present on Host-Synced rooms)
  scopeTabs.forEach((btn) => {
    btn.addEventListener('click', () => {
      activeScope = btn.dataset.timerScope;
      renderTimer();
    });
  });

  function activeEndpoint() {
    return activeScope === 'individual' ? endpoints.myTimerUrl : endpoints.timerUrl;
  }

  if (startBtn) {
    startBtn.addEventListener('click', async () => {
      const res = await postJson(activeEndpoint(), { action: 'start' });
      applyState(res, false);
    });
  }
  if (pauseBtn) {
    pauseBtn.addEventListener('click', async () => {
      const res = await postJson(activeEndpoint(), { action: 'pause' });
      applyState(res, false);
    });
  }
  if (resetBtn) {
    resetBtn.addEventListener('click', async () => {
      const res = await postJson(activeEndpoint(), { action: 'reset' });
      applyState(res, false);
    });
  }
  if (completeBtn) {
    completeBtn.addEventListener('click', async () => {
      const res = await postJson(endpoints.myTimerUrl, { action: 'complete' });
      if (res.logged) playChime();
      applyState(res, false);
    });
  }
  modeTabs.forEach((tab) => {
    tab.addEventListener('click', async () => {
      if (activeScope === 'synced' && !data.room.is_host) return;
      const res = await postJson(activeEndpoint(), {
        action: 'switch_mode',
        mode: tab.dataset.roomMode,
      });
      applyState(res, false);
    });
  });

  // Update my study task/subject
  if (taskForm && taskInput) {
    taskForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const btn = taskForm.querySelector('button[type="submit"]');
      const res = await postJson(endpoints.taskUrl, { current_task: taskInput.value });
      if (res.ok) {
        if (btn) {
          const orig = btn.textContent;
          btn.textContent = 'Updated!';
          setTimeout(() => { btn.textContent = orig; }, 1500);
        }
        pollState();
      }
    });
  }

  // Chat & quick reactions
  if (chatForm && chatInput) {
    chatForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const content = chatInput.value.trim();
      if (!content) return;
      chatInput.value = '';
      const res = await postJson(endpoints.messageUrl, { message_type: 'chat', content });
      if (res.ok && res.message) {
        appendMessages([res.message]);
      }
    });
  }

  document.querySelectorAll('[data-reaction]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const res = await postJson(endpoints.messageUrl, {
        message_type: 'reaction',
        content: btn.dataset.reaction,
      });
      if (res.ok && res.message) {
        appendMessages([res.message]);
      }
    });
  });

  // Invite friends
  document.querySelectorAll('[data-invite-user]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      const res = await postJson(endpoints.inviteUrl, { user_id: Number(btn.dataset.inviteUser) });
      if (res.ok) {
        btn.textContent = res.already_member ? 'In Room' : 'Invited';
      } else {
        btn.disabled = false;
      }
    });
  });

  // Copy room share link
  if (copyLinkBtn) {
    copyLinkBtn.addEventListener('click', async () => {
      const url = copyLinkBtn.dataset.roomUrl;
      try {
        await navigator.clipboard.writeText(url);
        const orig = copyLinkBtn.textContent;
        copyLinkBtn.textContent = 'Copied Link!';
        setTimeout(() => { copyLinkBtn.textContent = orig; }, 2000);
      } catch (e) {
        window.prompt('Share this Study Room link:', url);
      }
    });
  }

  applyState(data, true);
})();
