let voiceMuted = true;
let lastSpokenEventId = null;
let cachedSpanishVoice = null;
let selectedQueue = localStorage.getItem('lol_coach_queue') || 'Solo/Dúo';
let selectedDashQueue = 'solo';
let _flexQueueNotice = '';
let _autoAnalyzeTriggered = false;

function _getAnalysisAgeMinutes(analyzedAt) {
  if (!analyzedAt) return Infinity;
  const s = String(analyzedAt).trim();
  const m = s.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?/);
  let dt = null;
  if (m) {
    dt = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4]), Number(m[5]), Number(m[6] || 0));
  } else {
    const parsed = new Date(s);
    if (!Number.isNaN(parsed.getTime())) dt = parsed;
  }
  if (!dt || Number.isNaN(dt.getTime())) return Infinity;
  return (Date.now() - dt.getTime()) / 60000;
}

function maybeAutoAnalyzeProfile(prof) {
  if (_autoAnalyzeTriggered) return;
  const ageMin = prof ? _getAnalysisAgeMinutes(prof.analyzed_at) : Infinity;
  const isStale = ageMin > 15;
  const needsRefresh = !prof
    || Number(prof.games_analyzed || 0) < 12
    || !prof.micro_macro
    || !Array.isArray(prof.roles_breakdown)
    || prof.roles_breakdown.length === 0
    || isStale;
  if (!needsRefresh) {
    _autoAnalyzeTriggered = true;
    return;
  }
  _autoAnalyzeTriggered = true;
  const atEl = document.getElementById('dash-analyzed-at');
  const topTxt = document.getElementById('btn-topbar-analyze-txt');
  const hadData = Boolean(prof && Number(prof.games_analyzed || 0) >= 12);
  if (topTxt && topTxt.textContent === 'Analizar perfil') {
    topTxt.textContent = '🔄 Actualizando...';
  }
  if (!hadData && atEl && !atEl.textContent.includes('Cargando')) {
    atEl.textContent = '⏳ Actualizando perfil desde servidor...';
    atEl.style.color = 'var(--accent-text)';
  }
  fetch('/api/analyze-profile', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ queue: 'solo' }),
  })
    .then(r => r.json().then(j => ({ ok: r.ok, data: j })).catch(() => ({ ok: false, data: {} })))
    .then(({ ok, data: res }) => {
      if (topTxt && topTxt.textContent === '🔄 Actualizando...') {
        topTxt.textContent = 'Analizar perfil';
      }
      if (ok && res && res.ok) {
        if (atEl) atEl.style.color = '';
        _lastIdleDashSig = '';
        fetchState();
      } else if (!hadData && atEl && res && res.error) {
        atEl.textContent = `⚠️ ${res.error}`;
        atEl.style.color = '#fca5a5';
      }
    })
    .catch(() => {
      if (topTxt && topTxt.textContent === '🔄 Actualizando...') {
        topTxt.textContent = 'Analizar perfil';
      }
    });
}

function toggleCompactMode(forceState) {
  const on = typeof forceState === 'boolean'
    ? (document.body.classList.toggle('compact-mode', forceState), forceState)
    : document.body.classList.toggle('compact-mode');
  try { localStorage.setItem('eloforge_compact', on ? '1' : '0'); } catch (e) {}
  const btn = document.getElementById('btn-compact');
  if (btn) {
    btn.classList.toggle('active', on);
    btn.textContent = on ? 'Compacto: ON' : 'Compacto: OFF';
  }
  const chk = document.getElementById('pref-compact-mode');
  if (chk) chk.checked = on;
}

function initCompactMode() {
  try {
    const on = localStorage.getItem('eloforge_compact') === '1';
    if (on) document.body.classList.add('compact-mode');
    const btn = document.getElementById('btn-compact');
    if (btn) {
      btn.classList.toggle('active', on);
      btn.textContent = on ? 'Compacto: ON' : 'Compacto: OFF';
    }
    const chk = document.getElementById('pref-compact-mode');
    if (chk) chk.checked = on;
  } catch (e) {}
}

function renderStageSvg(key) {
  const k = String(key || 'early').toLowerCase();
  const cOn = k === 'late' ? 'var(--gold)' : 'var(--accent)';
  const cOff = 'rgba(148, 163, 184, 0.28)';
  const b1 = cOn;
  const b2 = (k === 'mid' || k === 'late') ? cOn : cOff;
  const b3 = k === 'late' ? cOn : cOff;
  return `<svg class="stage-svg-ico" viewBox="0 0 18 14" aria-hidden="true"><rect x="1" y="7" width="4" height="6" rx="1" fill="${b1}"/><rect x="7" y="4" width="4" height="9" rx="1" fill="${b2}"/><rect x="13" y="1" width="4" height="12" rx="1" fill="${b3}"/></svg>`;
}

function renderSupportEvoHtml(evo) {
  if (!evo || !evo.name) return '';
  const ico = evo.icon ? `<img class="sup-evo-ico" src="${evo.icon}" alt="${evo.name}" />` : '';
  const evoTip = `Ítem evolucionado de Soporte que ocupa 1 de tus 6 slots de inventario (Misión Support 2026 reserva los Pinks aparte).`.replace(/"/g, '&quot;');
  return `${ico}<div class="sup-evo-body" data-tip-title="Evolución Soporte · ${String(evo.name).replace(/"/g, '&quot;')}" data-tip="${evoTip}">
    <div class="sup-evo-title">🛡️ Evolución Soporte: <strong>${evo.name}</strong></div>
    <div class="sup-evo-reason">${evo.reason || ''}</div>
  </div>`;
}

async function selectDashQueue(q) {
  selectedDashQueue = q === 'flex' ? 'flex' : 'solo';
  _flexQueueNotice = '';
  const sBtn = document.getElementById('dash-q-solo');
  const fBtn = document.getElementById('dash-q-flex');
  if (sBtn) sBtn.classList.toggle('active', selectedDashQueue === 'solo');
  if (fBtn) fBtn.classList.toggle('active', selectedDashQueue === 'flex');
  _lastIdleDashSig = '';
  const atEl = document.getElementById('dash-analyzed-at');
  if (selectedDashQueue === 'flex') {
    if (atEl) {
      atEl.textContent = '⏳ Cargando datos de Flexible...';
      atEl.style.color = 'var(--accent-text)';
    }
    try {
      const res = await fetch('/api/analyze-profile', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ queue: 'flex' }),
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok || !j.ok) {
        _flexQueueNotice = `⚠️ Flexible no disponible: ${j.error || `HTTP ${res.status}`}`;
        if (atEl) {
          atEl.textContent = _flexQueueNotice;
          atEl.style.color = '#fca5a5';
        }
        return;
      }
      if (atEl) atEl.style.color = '';
    } catch (e) {
      _flexQueueNotice = '⚠️ No se pudo conectar para cargar Flexible.';
      if (atEl) {
        atEl.textContent = _flexQueueNotice;
        atEl.style.color = '#fca5a5';
      }
      return;
    }
  } else if (atEl) {
    atEl.style.color = '';
  }
  fetchState();
}
const DEFAULT_NEURAL_VOICE = 'es-CL-LorenzoNeural';

function selectQueue(q) {
  selectedQueue = q;
  localStorage.setItem('lol_coach_queue', q);
  fetchState();
}

// Cola de reproducción HTML5 <audio> para que no se pisen 2 frases seguidas
const audioQueue = [];
let isPlayingAudio = false;
const ttsAudioEl = new Audio();
ttsAudioEl.volume = 1.0;

function getSelectedVoice() {
  const sel = document.getElementById('voice-select');
  if (sel && sel.value) return sel.value;
  return localStorage.getItem('lol_coach_voice') || DEFAULT_NEURAL_VOICE;
}

function initVoiceSelector() {
  const saved = localStorage.getItem('lol_coach_voice');
  const sel = document.getElementById('voice-select');
  if (sel && saved) {
    const exists = Array.from(sel.options).some(o => o.value === saved);
    if (exists) sel.value = saved;
  }
}

function onVoiceChange() {
  const sel = document.getElementById('voice-select');
  if (sel && sel.value) {
    localStorage.setItem('lol_coach_voice', sel.value);
  }
}

function pickSpanishVoice() {
  if (!('speechSynthesis' in window)) return null;
  const voices = window.speechSynthesis.getVoices() || [];
  if (!voices.length) return null;
  const preferred =
    voices.find(v => /es-(419|MX|AR|CL|CO|ES)/i.test(v.lang)) ||
    voices.find(v => v.lang && v.lang.toLowerCase().startsWith('es')) ||
    voices.find(v => /spanish|español|sabina|helena|pablo|laura/i.test(v.name || ''));
  cachedSpanishVoice = preferred || voices[0];
  return cachedSpanishVoice;
}

if ('speechSynthesis' in window) {
  window.speechSynthesis.onvoiceschanged = () => pickSpanishVoice();
  pickSpanishVoice();
}

function speakFallbackBrowser(text, onDone) {
  if (!('speechSynthesis' in window)) {
    if (onDone) onDone();
    return;
  }
  try {
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = 'es-CL';
    utter.volume = 1.0;
    utter.rate = 1.05;
    const v = cachedSpanishVoice || pickSpanishVoice();
    if (v) utter.voice = v;
    utter.onend = () => { if (onDone) onDone(); };
    utter.onerror = () => { if (onDone) onDone(); };
    window.speechSynthesis.speak(utter);
  } catch (e) {
    if (onDone) onDone();
  }
}

async function processAudioQueue() {
  if (isPlayingAudio || audioQueue.length === 0) return;
  const item = audioQueue.shift();
  if (!item || (!item.force && voiceMuted)) {
    processAudioQueue();
    return;
  }

  isPlayingAudio = true;
  const finish = () => {
    isPlayingAudio = false;
    processAudioQueue();
  };

  try {
    const voice = getSelectedVoice();
    const url = `/api/tts?text=${encodeURIComponent(item.text)}&voice=${encodeURIComponent(voice)}`;
    const res = await fetch(url);
    if (!res.ok) throw new Error('TTS HTTP ' + res.status);
    const blob = await res.blob();
    const objUrl = URL.createObjectURL(blob);

    ttsAudioEl.onended = () => {
      URL.revokeObjectURL(objUrl);
      finish();
    };
    ttsAudioEl.onerror = () => {
      URL.revokeObjectURL(objUrl);
      speakFallbackBrowser(item.text, finish);
    };
    ttsAudioEl.src = objUrl;
    await ttsAudioEl.play();
  } catch (e) {
    // Fallback automático a speechSynthesis si falla la red o el bloqueo de autoplay
    speakFallbackBrowser(item.text, finish);
  }
}

function enqueueVoice(text, force = false) {
  if (!text || (!force && voiceMuted)) return;
  if (force) {
    audioQueue.length = 0;
    try {
      ttsAudioEl.pause();
      ttsAudioEl.currentTime = 0;
    } catch (e) {}
    if ('speechSynthesis' in window) window.speechSynthesis.cancel();
    isPlayingAudio = false;
  }
  audioQueue.push({ text, force });
  processAudioQueue();
}

function testVoice() {
  if (voiceMuted) {
    toggleMute();
  }
  enqueueVoice('Coach de voz activo', true);
}

async function toggleMute() {
  try {
    const res = await fetch('/api/mute', { method: 'POST' });
    const data = await res.json();
    updateMuteButton(data.muted);
    if (data.muted) {
      audioQueue.length = 0;
      try { ttsAudioEl.pause(); } catch (e) {}
      if ('speechSynthesis' in window) window.speechSynthesis.cancel();
      isPlayingAudio = false;
    }
  } catch (e) {}
}

function updateMuteButton(muted) {
  voiceMuted = Boolean(muted);
  const btn = document.getElementById('btn-mute');
  if (!btn) return;
  const icoOn = '<svg class="svg-ico" viewBox="0 0 24 24" fill="none" stroke="#6ee7b7" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>';
  const icoOff = '<svg class="svg-ico" viewBox="0 0 24 24" fill="none" stroke="#f87171" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg>';
  btn.innerHTML = voiceMuted ? `${icoOff}<span>Voz: OFF</span>` : `${icoOn}<span>Voz: ON</span>`;
}

function processVoiceEvents(voiceData) {
  // EloForge es 100% visual (sin reproducción de voz) para cumplimiento estricto de políticas de Riot Games.
}

async function setDemo(mode) {
  try {
    await fetch(`/api/demo/${mode}`, { method: 'POST' });
    if (mode === 'champ_select') activeMainTab = 'champ';
    else if (mode === 'in_game') activeMainTab = 'live';
    else if (mode === 'off' && (activeMainTab === 'champ' || activeMainTab === 'live')) {
      activeMainTab = 'perfil';
    }
    fetchState();
  } catch (e) {}
}

const expandedMatches = new Set();
let historyScope = 'block';

function setHistoryScope(scope) {
  historyScope = scope === 'all' ? 'all' : 'block';
  const bBtn = document.getElementById('hscope-block');
  const aBtn = document.getElementById('hscope-all');
  if (bBtn) bBtn.classList.toggle('active', historyScope === 'block');
  if (aBtn) aBtn.classList.toggle('active', historyScope === 'all');
  _lastBlockSig = '';
  fetchState();
}

let selectedRuneVariant = 'standard';
let _latestRuneVariants = [];
let _lastCsChamp = '';

async function applyRunesToLoL() {
  const btn = document.getElementById('btn-apply-runes');
  const st = document.getElementById('apply-runes-status');
  if (btn) btn.disabled = true;
  if (st) {
    st.classList.remove('hidden');
    st.textContent = 'Aplicando página de runas en tu cliente de LoL...';
  }
  try {
    const res = await fetch('/api/apply-runes', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ variant: selectedRuneVariant }),
    });
    const data = await res.json();
    if (st) {
      st.textContent = data.ok ? `✅ ${data.message}` : `❌ ${data.error || 'No se pudo aplicar.'}`;
    }
  } catch (e) {
    if (st) st.textContent = '❌ Error de conexión local.';
  } finally {
    if (btn) btn.disabled = false;
  }
}

let _efToastTimer = null;
function showEfToast(msg, isError = false) {
  const el = document.getElementById('ef-toast');
  if (!el || !msg) return;
  el.textContent = msg;
  el.classList.toggle('is-error', Boolean(isError));
  el.classList.remove('hidden');
  if (_efToastTimer) clearTimeout(_efToastTimer);
  _efToastTimer = setTimeout(() => {
    el.classList.add('hidden');
  }, 4200);
}

async function applyAllToLoL() {
  const btn = document.getElementById('btn-apply-all');
  const st = document.getElementById('apply-runes-status');
  if (btn) btn.disabled = true;
  if (st) {
    st.classList.remove('hidden');
    st.textContent = 'Aplicando Runas, Hechizos e Item Set en LoL...';
  }
  try {
    const res = await fetch('/api/apply-all', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ variant: selectedRuneVariant }),
    });
    const data = await res.json();
    if (res.ok && data.ok) {
      const msg = data.message || '✅ Aplicado en LoL';
      if (st) st.textContent = msg;
      showEfToast(msg, false);
    } else {
      const err = (data.errors && data.errors[0]) || data.error || data.message || 'No se pudo aplicar en LoL.';
      if (st) st.textContent = `❌ ${err}`;
      showEfToast(`⚠️ ${err}`, true);
    }
  } catch (e) {
    if (st) st.textContent = '❌ Error de conexión local.';
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function toggleCsAutoApplyOnLock(checked) {
  try {
    const res = await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ preferences: { auto_apply_on_lock: Boolean(checked) } }),
    });
    if (res.ok) {
      showEfToast(
        checked
          ? '⚡ Auto al fijar activado (aplicará 1 vez al fijar campeón)'
          : 'Auto al fijar desactivado',
        false
      );
    }
  } catch (e) {}
}

let _draftTab = 'mains';
let _lastSeenAutoToastId = null;

function selectDraftTab(tab) {
  _draftTab = tab === 'ideals' ? 'ideals' : 'mains';
  _cpExtraOpen = false;
  const bM = document.getElementById('cp-tab-mains');
  const bI = document.getElementById('cp-tab-ideals');
  if (bM) bM.classList.toggle('active', _draftTab === 'mains');
  if (bI) bI.classList.toggle('active', _draftTab === 'ideals');
  if (window._lastCsDataPayload) {
    renderChampSelect(window._lastCsDataPayload);
  }
}

async function applySpellsToLoL() {
  const btn = document.getElementById('btn-apply-spells');
  const st = document.getElementById('apply-spells-status');
  if (btn) btn.disabled = true;
  if (st) {
    st.classList.remove('hidden');
    st.textContent = 'Aplicando hechizos en tu cliente de LoL...';
  }
  try {
    const res = await fetch('/api/apply-spells', { method: 'POST' });
    const data = await res.json();
    if (st) st.textContent = data.ok ? `✅ ${data.message}` : `⚠️ ${data.error || 'No se pudo aplicar.'}`;
  } catch (e) {
    if (st) st.textContent = '❌ Error de conexión local.';
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function applyItemSetToLoL(statusElId = 'apply-itemset-status', btnId = 'btn-apply-itemset') {
  const btn = document.getElementById(btnId);
  const st = document.getElementById(statusElId);
  if (btn) btn.disabled = true;
  if (st) {
    st.classList.remove('hidden');
    st.textContent = 'Exportando Item Set [EloForge] Build actual a LoL...';
  }
  try {
    const res = await fetch('/api/apply-item-set', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ variant: selectedRuneVariant }),
    });
    const data = await res.json();
    if (st) st.textContent = data.ok ? `✅ ${data.message}` : `⚠️ ${data.error || 'No se pudo exportar.'}`;
  } catch (e) {
    if (st) st.textContent = '❌ Error de conexión local.';
  } finally {
    if (btn) btn.disabled = false;
  }
}

function syncBodyModalLock() {
  const hasOpen = document.querySelectorAll('.modal-backdrop:not(.hidden)').length > 0;
  document.body.classList.toggle('modal-open', hasOpen);
}

async function openMobileQrModal() {
  const modal = document.getElementById('modal-mobile-qr');
  const img = document.getElementById('qr-modal-img');
  const urlEl = document.getElementById('qr-modal-url');
  const st = document.getElementById('qr-copy-status');
  if (st) st.textContent = '';
  if (modal) modal.classList.remove('hidden');
  syncBodyModalLock();
  try {
    const res = await fetch('/api/mobile-qr');
    const data = await res.json();
    if (data.ok) {
      if (img) img.src = data.qr_data_uri;
      if (urlEl) urlEl.value = data.url;
    } else if (urlEl) {
      urlEl.value = 'No se pudo generar el QR';
    }
  } catch (e) {
    if (urlEl) urlEl.value = 'Error de conexión local';
  }
}

async function copyMobileQrUrl() {
  const urlEl = document.getElementById('qr-modal-url');
  const st = document.getElementById('qr-copy-status');
  if (!urlEl || !urlEl.value) return;
  try {
    await navigator.clipboard.writeText(urlEl.value);
    if (st) st.textContent = '✅ Link copiado al portapapeles';
  } catch (e) {
    urlEl.select();
    document.execCommand('copy');
    if (st) st.textContent = '✅ Link copiado';
  }
}

function renderTrendSparkline(points, key, label, color, targetVal, unit) {
  const vals = points.map(p => Number(p[key]) || 0);
  const maxV = Math.max(...vals, targetVal || 1, 1) * 1.15;
  const w = 260, h = 60, pad = 6;
  const step = vals.length > 1 ? (w - pad * 2) / (vals.length - 1) : 0;
  const coords = vals.map((v, i) => {
    const x = pad + i * step;
    const y = h - pad - (v / maxV) * (h - pad * 2);
    return [x, y, v, points[i].champ];
  });
  const poly = coords.map(c => `${c[0].toFixed(1)},${c[1].toFixed(1)}`).join(' ');
  const dots = coords.map(c => `<circle cx="${c[0].toFixed(1)}" cy="${c[1].toFixed(1)}" r="3.5" fill="${color}"><title>${c[3]}: ${c[2]}${unit}</title></circle>`).join('');
  let targetLine = '';
  if (targetVal) {
    const ty = h - pad - (targetVal / maxV) * (h - pad * 2);
    targetLine = `<line x1="${pad}" y1="${ty.toFixed(1)}" x2="${w - pad}" y2="${ty.toFixed(1)}" stroke="rgba(255,255,255,0.22)" stroke-dasharray="4 3" stroke-width="1" />`;
  }
  const latest = vals[vals.length - 1];
  return `<div class="trend-card">
    <div class="trend-header"><span>${label}</span><strong style="color:${color};">Última: ${latest}${unit}</strong></div>
    <svg class="trend-svg" viewBox="0 0 ${w} ${h}">
      ${targetLine}
      <polyline fill="none" stroke="${color}" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round" points="${poly}" />
      ${dots}
    </svg>
  </div>`;
}

function formatRoleLabel(role) {
  const r = String(role || '--').trim().toUpperCase();
  if (r === 'SUPPORT' || r === 'UTILITY') return 'SUP';
  if (r === 'MIDDLE') return 'MID';
  if (r === 'BOTTOM') return 'ADC';
  if (r === 'JUNGLE') return 'JUNGLA';
  return r;
}

function toggleMatchDetail(matchId) {
  const wasOpen = expandedMatches.has(matchId);
  // Modo Acordeón: cerrar cualquier otra partida abierta antes de abrir la seleccionada
  expandedMatches.forEach(prevId => {
    if (prevId !== matchId) {
      const prevEl = document.getElementById(`md-row-${prevId}`);
      const prevArr = document.getElementById(`md-arr-${prevId}`);
      if (prevEl) prevEl.classList.add('hidden');
      if (prevArr) prevArr.textContent = '▾';
    }
  });
  expandedMatches.clear();
  if (!wasOpen) {
    expandedMatches.add(matchId);
  }
  const el = document.getElementById(`md-row-${matchId}`);
  const arrow = document.getElementById(`md-arr-${matchId}`);
  if (el) el.classList.toggle('hidden', !expandedMatches.has(matchId));
  if (arrow) arrow.textContent = expandedMatches.has(matchId) ? '▴' : '▾';
}

let _openTopChampIdx = null;
function toggleTopChampDetail(idx) {
  const same = (_openTopChampIdx === idx);
  document.querySelectorAll('.champ-acc-detail').forEach(el => el.classList.add('hidden'));
  document.querySelectorAll('.champ-acc-arr').forEach(el => { el.textContent = '▾'; });
  if (same) {
    _openTopChampIdx = null;
    return;
  }
  _openTopChampIdx = idx;
  const det = document.getElementById(`top-champ-det-${idx}`);
  const arr = document.getElementById(`top-champ-arr-${idx}`);
  if (det) det.classList.remove('hidden');
  if (arr) arr.textContent = '▴';
}

const QUICK_NOTE_TAGS = ['Buen early', 'Mal posicionamiento', 'Tilt', 'Gankeado', 'Carreé late', 'Draft difícil'];

function toggleNoteTag(btn) {
  if (!btn) return;
  btn.classList.toggle('active');
}

async function saveMatchNoteUI(matchKey, boxId) {
  const box = document.getElementById(boxId);
  if (!box) return;
  const tags = Array.from(box.querySelectorAll('.ntag-btn.active')).map(b => b.dataset.tag);
  const input = box.querySelector('.note-text-input');
  const st = box.querySelector('.note-save-status');
  const text = input ? input.value.trim() : '';
  if (st) st.textContent = 'Guardando...';
  try {
    const res = await fetch('/api/match-note', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ match_key: matchKey, tags, text }),
    });
    const data = await res.json();
    if (st) st.textContent = data.ok ? '✅ Nota guardada' : `❌ ${data.error || 'Error'}`;
    if (data.ok) {
      _lastBlockSig = '';
      fetchState();
    }
  } catch (e) {
    if (st) st.textContent = '❌ Error de conexión.';
  }
}

function renderMatchNoteEditor(g, matchId) {
  const mkey = g.match_key || `${g.Fecha}|${g.Champ}`;
  const note = g.note || {};
  const savedTags = new Set(Array.isArray(note.tags) ? note.tags : []);
  const savedText = String(note.text || '').replace(/"/g, '&quot;');
  const boxId = `mnote-${matchId}`;
  const safeKey = String(mkey).replace(/'/g, "\\'");
  const tagBtns = QUICK_NOTE_TAGS.map(t =>
    `<button type="button" class="ntag-btn ${savedTags.has(t) ? 'active' : ''}" data-tag="${t}" onclick="toggleNoteTag(this)">${t}</button>`
  ).join('');
  return `<div id="${boxId}" class="note-box" onclick="event.stopPropagation()">
    <div class="note-box-hdr">
      <span>📝 <strong>Mi Nota Post-Partida</strong></span>
      <span class="note-save-status muted" style="font-size:0.74rem;">${note.updated_at ? `Guardada: ${note.updated_at}` : ''}</span>
    </div>
    <div class="note-tags-row">${tagBtns}</div>
    <div class="note-input-row">
      <input type="text" class="input-field note-text-input" value="${savedText}" placeholder="Ej: Morí por facecheck antes del Dragón / gané nivel 2..." maxlength="400" />
      <button type="button" class="btn btn-primary" style="padding:6px 12px;font-size:0.8rem;" onclick="saveMatchNoteUI('${safeKey}', '${boxId}')">💾 Guardar nota</button>
    </div>
  </div>`;
}

function renderCoachFirstMatchHeader(g) {
  const queueStr = String(g.Cola || '').trim();
  const isAram = /aram/i.test(queueStr);
  const isNormal = /normal/i.test(queueStr);
  const isRanked = !isAram && !isNormal;
  const resRaw = String(g.Resultado || '').trim();
  const isWin = /^(v|victoria|win|true)$/i.test(resRaw);
  const isLoss = /^(d|derrota|loss|false)$/i.test(resRaw);
  const resDisplay = isWin ? 'Victoria' : (isLoss ? 'Derrota' : resRaw);
  const lpDelta = g.LP_delta !== undefined && g.LP_delta !== null && String(g.LP_delta).trim() !== ''
    ? Number(g.LP_delta)
    : null;
  const lpTxt = (lpDelta !== null && !Number.isNaN(lpDelta) && lpDelta !== 0)
    ? ` (${lpDelta > 0 ? '+' : ''}${lpDelta} PL)`
    : '';
  const resIcon = isWin ? '🟢' : (isLoss ? '🔴' : '⚪');
  const resCls = isWin ? 'cf-ok' : (isLoss ? 'cf-bad' : 'cf-neu');
  const resLabel = resDisplay ? `${resIcon} ${resDisplay}${lpTxt}` : '⚪ Resultado no registrado';
  const gradeTag = g.grade ? `<span class="cf-grade-pill">FORGE ${g.grade}</span>` : '';

  // 1) Logro de entrenamiento (separado del resultado; nunca mezclar Misión 5p en ARAM/Normal)
  let habitHtml = '';
  const activeM = (window._lastBlockTrainingMission && window._lastBlockTrainingMission.active)
    ? window._lastBlockTrainingMission.active
    : null;
  const normRole = (r) => {
    const s = String(r || '').trim().toUpperCase();
    if (s === 'BOTTOM' || s === 'BOT' || s === 'ADC') return 'ADC';
    if (s === 'UTILITY' || s === 'SUP' || s === 'SUPPORT' || s === 'SOPORTE') return 'SUPPORT';
    if (s === 'JUNGLE' || s === 'JG' || s === 'JUNGLA') return 'JUNGLE';
    if (s === 'MIDDLE' || s === 'MID') return 'MID';
    if (s === 'TOP') return 'TOP';
    return s;
  };
  if (isAram) {
    const kpV = Number(g.KP || 0);
    const ok = kpV >= 60;
    habitHtml = `<span class="${ok ? 'cf-ok' : 'cf-warn'}">${ok ? '🟢' : '🟡'} ${kpV}% KP en ARAM</span> <span class="muted">(ref. ≥ 60%)</span>`;
  } else if (isNormal) {
    habitHtml = `<span class="cf-neu">ℹ️ Partida Normal</span> <span class="muted">(${g.D} muertes · ${g.CS_min} CS/m · sin Misión 5p)</span>`;
  } else if (activeM && normRole(activeM.role) === normRole(g.Rol)) {
    const mk = activeM.metric_key;
    const tgt = Number(activeM.target_value);
    const dir = activeM.direction || '<=';
    let val = null;
    let unit = '';
    if (mk === 'deaths') { val = Number(g.D); unit = 'muertes'; }
    else if (mk === 'cs_min') { val = Number(g.CS_min); unit = 'CS/m'; }
    else if (mk === 'kp') { val = Number(g.KP); unit = '% KP'; }
    else if (mk === 'vspm') {
      const dur = Math.max(1, Number(g.Duracion_min || 1));
      val = Math.round((Number(g.Vision || 0) / dur) * 100) / 100;
      unit = 'VSPM';
    } else if (mk === 'pinks') { val = Number(g.Pinks || 0); unit = 'pinks'; }
    if (val !== null && !Number.isNaN(val) && !Number.isNaN(tgt)) {
      const met = dir === '<=' ? (val <= tgt) : (val >= tgt);
      const habitNote = (met && isLoss) ? ' · hábito cumplido pese a derrota' : '';
      habitHtml = `<span class="${met ? 'cf-ok' : 'cf-bad'}">${met ? '🟢' : '🔴'} ${val} ${unit} vs. meta ${dir === '<=' ? '≤' : '≥'} ${tgt}</span><span class="muted">${habitNote}</span>`;
    } else {
      habitHtml = `<span class="cf-neu">🎯 Misión ${activeM.title || ''}</span>`;
    }
  } else if (isRanked && activeM) {
    habitHtml = `<span class="cf-neu">ℹ️ Fuera del rol de tu misión</span> <span class="muted">(jugaste ${formatRoleLabel(g.Rol)} · misión en ${activeM.role_es || activeM.role})</span>`;
  } else {
    const dNum = Number(g.D || 0);
    const okD = dNum <= 5;
    habitHtml = `<span class="${okD ? 'cf-ok' : 'cf-warn'}">${okD ? '🟢' : '🟡'} ${dNum} muertes · ${g.CS_min} CS/m · ${g.KP}% KP</span>`;
  }

  // 3) Aprendizaje para la próxima (1 frase accionable coherente con la partida y tu rol)
  const learningTxt = String(g.verdict || '').trim()
    || (Number(g.D || 0) >= 6
      ? 'Prioriza posicionamiento seguro y evita intercambios aislados sin información del mapa.'
      : 'Mantén la consistencia en tu fase de líneas y convierte tus ventajas en presión de objetivos.');

  return `<div class="cf-post-grid">
    <div class="cf-post-card">
      <div class="cf-post-lbl" data-tip-title="Logro de entrenamiento" data-tip="Evalúa si cumpliste tu Misión Prioritaria (5p) en esta partida, independientemente de ganar o perder.">🎯 Logro de entrenamiento</div>
      <div class="cf-post-val">${habitHtml}</div>
    </div>
    <div class="cf-post-card">
      <div class="cf-post-lbl" data-tip-title="Resultado de partida" data-tip="Victoria o Derrota junto a tu calificación FORGE (/100) basada en impacto real en la partida.">🏆 Resultado de partida</div>
      <div class="cf-post-val"><span class="${resCls}">${resLabel}</span> ${gradeTag}</div>
    </div>
    <div class="cf-post-card">
      <div class="cf-post-lbl" data-tip-title="Aprendizaje para la próxima" data-tip="Conclusión accionable generada a partir de tus estadísticas y rol en esta partida.">💡 Aprendizaje para la próxima</div>
      <div class="cf-post-val cf-learning">${learningTxt}</div>
    </div>
  </div>`;
}

function renderMatchDetailHtml(g, matchId) {
  const det = g.detail;
  const noteEditor = renderMatchNoteEditor(g, matchId);
  const verdictBanner = renderCoachFirstMatchHeader(g);
  if (!det || (!det.allies?.length && !det.enemies?.length)) {
    return `<div class="match-detail-box muted">
      ${verdictBanner}
      Detalle 5v5 (ítems y jugadores) se guarda automáticamente a partir de tus próximas partidas.
      Resumen guardado: <strong>${g.Champ}</strong> (${formatRoleLabel(g.Rol)}) · ${g.K}/${g.D}/${g.A} · ${g.CS_min} CS/m · ${g.KP}% KP · ${g.Duracion_min} min.
      ${noteEditor}
    </div>`;
  }

  const ts = det.teams_summary || null;
  const allP = [...(det.allies || []), ...(det.enemies || [])];
  const maxDmg = Math.max(1, Number((ts && ts.max_damage) || 0), ...allP.map(p => Number(p.damage || 0)));
  const fmtK = (n) => (Number(n || 0) >= 1000 ? `${(Number(n) / 1000).toFixed(1)}k` : `${Number(n || 0)}`);

  const renderTeamBlock = (players, teamLabel, isWin, isAlly) => {
    const resTxt = isWin === true ? 'Victoria' : (isWin === false ? 'Derrota' : '');
    const hdrCls = isWin === true ? 'op-team-win' : (isWin === false ? 'op-team-loss' : (isAlly ? 'op-team-win' : 'op-team-loss'));
    const teamKillsTotal = Math.max(1, (players || []).reduce((acc, x) => acc + (Number(x.kills) || 0), 0));
    const rowsHtml = (players || []).map(p => {
      const cImg = p.champion_icon ? `<img class="op-champ-ava" src="${p.champion_icon}" alt="${p.champion}" loading="lazy" />` : '';
      const lvl = p.champ_level ? `<span class="op-lvl-badge">${p.champ_level}</span>` : '';
      const sp1 = p.spell1_icon ? `<img class="op-mini-ico" src="${p.spell1_icon}" alt="spell" loading="lazy" />` : '<span class="op-mini-empty"></span>';
      const sp2 = p.spell2_icon ? `<img class="op-mini-ico" src="${p.spell2_icon}" alt="spell" loading="lazy" />` : '<span class="op-mini-empty"></span>';
      const rk1 = p.keystone_icon ? `<img class="op-mini-ico round" src="${p.keystone_icon}" alt="rune" loading="lazy" />` : '<span class="op-mini-empty round"></span>';
      const rk2 = p.sub_style_icon ? `<img class="op-mini-ico round sub" src="${p.sub_style_icon}" alt="sub" loading="lazy" />` : '<span class="op-mini-empty round"></span>';
      const meTag = p.is_me ? '<span class="op-me-pill">TÚ</span>' : '';
      const rawBadge = String(p.badge || '').toUpperCase();
      const badgeHtml = (rawBadge === 'FORJA' || rawBadge === 'MVP')
        ? '<span class="op-badge-forja" data-tip-title="⚒️ FORJA" data-tip="Mejor rendimiento EloForge del equipo ganador en esta partida.">⚒️ FORJA</span>'
        : ((rawBadge === 'PILAR' || rawBadge === 'ACE') ? '<span class="op-badge-pilar" data-tip-title="🛡️ PILAR" data-tip="Mejor rendimiento EloForge del equipo perdedor en esta partida.">🛡️ PILAR</span>' : '');
      const rawSc = p.score !== undefined ? Number(p.score) : null;
      const sc100 = rawSc === null ? null : (rawSc <= 10 ? Math.round(rawSc * 10) : Math.round(rawSc));
      const fGrade = p.forge_grade || (sc100 === null ? '--' : (sc100 >= 92 ? 'S+' : (sc100 >= 85 ? 'S' : (sc100 >= 72 ? 'A' : (sc100 >= 55 ? 'B' : 'C')))));
      const fGradeCls = fGrade.startsWith('S') ? 'fg-s' : (fGrade === 'A' ? 'fg-a' : (fGrade === 'C' ? 'fg-c' : 'fg-b'));
      const forgeValHtml = sc100 !== null
        ? `<div class="op-forge-val"><span class="op-fg-grade ${fGradeCls}">${fGrade}</span><span class="op-fg-num">· ${sc100}</span></div>`
        : '<div class="op-forge-val">--</div>';
      const kdaRatio = p.kda !== undefined ? `${Number(p.kda).toFixed(2)}:1` : '--';
      const kpTxt = p.kp_pct !== undefined ? `(${p.kp_pct}%)` : '';
      const myPart = (Number(p.kills) || 0) + (Number(p.assists) || 0);
      const kpSpanHtml = kpTxt
        ? `<span class="muted op-kp-tip" data-tip-title="Participación en Kills (KP%)" data-tip="Participó en ${myPart} de ${teamKillsTotal} kills del equipo (${p.kp_pct}%).">${kpTxt}</span>`
        : '';
      const dmgVal = Number(p.damage || 0);
      const dmgPct = Math.max(4, Math.min(100, Math.round((dmgVal / maxDmg) * 100)));
      const dmgStr = dmgVal > 0 ? dmgVal.toLocaleString('es-CL') : '--';
      const pinksVal = Number(p.pinks !== undefined ? p.pinks : 0);
      const pinksLbl = pinksVal === 1 ? '1 pink' : `${pinksVal} pinks`;
      const isLiveSnap = det.source === 'live_client' || (!det.teams_summary && allP.every(x => Number(x.damage || 0) === 0));
      const pinksSubHtml = isLiveSnap ? '' : `<div class="op-vis-sub">${pinksLbl}</div>`;
      const csM = p.cs_per_min !== undefined ? `${p.cs_per_min}/m` : '';
      const goldStr = p.gold ? fmtK(p.gold) : '--';

      const slots = Array.isArray(p.item_slots) && p.item_slots.length === 6
        ? p.item_slots
        : Array.from({ length: 6 }, (_, i) => (p.item_icons || [])[i] || '');
      const slotsHtml = slots.map(u => (
        u
          ? `<img class="op-item-ico" src="${u}" alt="item" loading="lazy" />`
          : '<span class="op-item-empty"></span>'
      )).join('');
      const trinketHtml = p.trinket_icon
        ? `<img class="op-item-ico op-trinket" src="${p.trinket_icon}" alt="trinket" loading="lazy" />`
        : '<span class="op-item-empty op-trinket"></span>';
      const questBootHtml = p.role_bound_item_icon
        ? `<img class="op-item-ico op-quest-boot" src="${p.role_bound_item_icon}" alt="Bota misión" data-tip-title="Bota en slot de misión Bot 2026" data-tip="Botas movidas al slot de misión de Bot 2026." loading="lazy" />`
        : '';

      return `<tr class="op-row ${p.is_me ? 'is-me' : ''}">
        <td class="op-col-player">
          <div class="op-player-cell">
            <div class="op-ava-wrap">${cImg}${lvl}</div>
            <div class="op-mini-col">${sp1}${sp2}</div>
            <div class="op-mini-col">${rk1}${rk2}</div>
            <div class="op-name-wrap">
              <div class="op-pname"><span class="op-pname-txt" title="${p.name || p.champion}">${p.name || p.champion}</span>${meTag}</div>
              <div class="op-cname">${p.champion}</div>
            </div>
          </div>
        </td>
        <td class="op-col-score">
          ${forgeValHtml}
          ${badgeHtml}
        </td>
        <td class="op-col-kda">
          <div class="op-kda-top"><span class="k-num">${p.kills}</span>/<span class="d-num">${p.deaths}</span>/<span class="a-num">${p.assists}</span> ${kpSpanHtml}</div>
          <div class="op-kda-sub">${kdaRatio}</div>
        </td>
        <td class="op-col-dmg">
          <div class="op-dmg-num">${dmgStr}</div>
          <div class="op-dmg-track"><div class="op-dmg-fill" style="width:${dmgVal > 0 ? dmgPct : 0}%;"></div></div>
        </td>
        <td class="op-col-vis">
          <div class="op-vis-top">${p.ward_score ?? 0} vis</div>
          ${pinksSubHtml}
        </td>
        <td class="op-col-cs">
          <div class="op-cs-top">${p.cs ?? 0} <span class="muted">(${csM})</span></div>
          <div class="op-cs-sub">${goldStr}</div>
        </td>
        <td class="op-col-items">
          <div class="op-items-row">${slotsHtml}${questBootHtml}<span class="op-item-sep"></span>${trinketHtml}</div>
        </td>
      </tr>`;
    }).join('');

    return `<div class="op-team-block ${hdrCls}">
      <div class="op-team-hdr">
        <span class="op-team-title">${teamLabel}</span>
        ${resTxt ? `<span class="op-team-res">${resTxt}</span>` : ''}
      </div>
      <div class="op-table-scroll">
        <table class="op-table">
          <colgroup>
            <col class="op-c-player" />
            <col class="op-c-forge" />
            <col class="op-c-kda" />
            <col class="op-c-dmg" />
            <col class="op-c-vis" />
            <col class="op-c-cs" />
            <col class="op-c-items" />
          </colgroup>
          <thead>
            <tr>
              <th>Jugador</th>
              <th class="center">FORGE</th>
              <th class="center">K/D/A</th>
              <th class="center">Daño</th>
              <th class="center">Visión</th>
              <th class="center">CS / Oro</th>
              <th>Ítems</th>
            </tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
    </div>`;
  };

  // Franja exclusiva EloForge: ⚔️ Tu Duelo Directo (TÚ vs rival de misma posición/índice)
  // Oculto en ARAM (no hay rival directo de carril); en snapshots live_client sin daño/oro omite 0 Daño / 0 Oro
  const isAramMatch = String(g.Cola || '').toUpperCase() === 'ARAM' || Boolean(det.draft_review && det.draft_review.is_aram);
  let duelStripHtml = '';
  const alliesArr = det.allies || [];
  const enemiesArr = det.enemies || [];
  const meIdx = alliesArr.findIndex(p => p && p.is_me);
  if (!isAramMatch && meIdx >= 0 && enemiesArr[meIdx]) {
    const meP = alliesArr[meIdx];
    const oppP = enemiesArr[meIdx];
    const dCs = (Number(meP.cs || 0) - Number(oppP.cs || 0));
    const hasDmgData = (Number(meP.damage || 0) > 0 || Number(oppP.damage || 0) > 0);
    const hasGoldData = (Number(meP.gold || 0) > 0 || Number(oppP.gold || 0) > 0);
    const dDmg = (Number(meP.damage || 0) - Number(oppP.damage || 0));
    const dGold = (Number(meP.gold || 0) - Number(oppP.gold || 0));
    const dDeaths = (Number(meP.deaths || 0) - Number(oppP.deaths || 0));
    const fmtSigned = (v, suffix = '') => `${v > 0 ? '+' : ''}${v}${suffix}`;
    const fmtSignedK = (v) => {
      const sign = v > 0 ? '+' : (v < 0 ? '-' : '');
      const absV = Math.abs(v);
      return absV >= 1000 ? `${sign}${(absV / 1000).toFixed(1)}k` : `${sign}${absV}`;
    };
    const clsPos = (v) => (v > 0 ? 'duel-pos' : (v < 0 ? 'duel-neg' : 'muted'));
    const clsDeaths = (v) => (v < 0 ? 'duel-pos' : (v > 0 ? 'duel-neg' : 'muted'));
    const meIco = meP.champion_icon ? `<img class="duel-ico" src="${meP.champion_icon}" alt="${meP.champion}" />` : '';
    const oppIco = oppP.champion_icon ? `<img class="duel-ico" src="${oppP.champion_icon}" alt="${oppP.champion}" />` : '';
    const statParts = [`<span class="${clsPos(dCs)}">${fmtSigned(dCs, ' CS')}</span>`];
    if (hasDmgData) statParts.push(`<span class="${clsPos(dDmg)}">${fmtSignedK(dDmg)} Daño</span>`);
    if (hasGoldData) statParts.push(`<span class="${clsPos(dGold)}">${fmtSignedK(dGold)} Oro</span>`);
    statParts.push(`<span class="${clsDeaths(dDeaths)}">${fmtSigned(dDeaths, ' Muertes')}</span>`);
    duelStripHtml = `<div class="ef-duel-strip" data-tip-title="Tu Duelo Directo" data-tip="Comparación directa de CS, Daño, Oro y Muertes frente a tu rival de la misma posición en esta partida.">
      <div class="ef-duel-title">⚔️ Tu duelo directo: ${meIco}<strong>${meP.champion}</strong> <span class="muted">vs</span> ${oppIco}<strong>${oppP.champion}</strong></div>
      <div class="ef-duel-stats">${statParts.join('<span class="muted">·</span>')}</div>
    </div>`;
  }

  let vsStripHtml = '';
  if (ts && ts.ally && ts.enemy) {
    const ak = Number(ts.ally.kills || 0), ek = Number(ts.enemy.kills || 0);
    const ag = Number(ts.ally.gold || 0), eg = Number(ts.enemy.gold || 0);
    const kPct = Math.round((ak / Math.max(1, ak + ek)) * 100);
    const gPct = Math.round((ag / Math.max(1, ag + eg)) * 100);
    const svgTurret = '<svg class="op-obj-svg" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M5 3h3v3h2V3h4v3h2V3h3v6l-2 2v7l2 2v1H5v-1l2-2v-7L5 9V3zm5 11v4h4v-4h-4z"/></svg>';
    const svgDragon = '<svg class="op-obj-svg" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2c2.2 1.8 3.6 3.7 4 6 1.8-.9 3.6-.8 5 .2-1.2 1.8-2.8 3.1-4.8 3.8.9 1.6 1.2 3.5.6 5.5-.7 2.2-2.6 3.7-4.8 4.5-2.2-.8-4.1-2.3-4.8-4.5-.6-2-.3-3.9.6-5.5-2-.7-3.6-2-4.8-3.8 1.4-1 3.2-1.1 5-.2.4-2.3 1.8-4.2 4-6zm0 6.5L9.5 12l2.5 3.5 2.5-3.5L12 8.5z"/></svg>';
    const svgBaron = '<svg class="op-obj-svg" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2l2.4 4.2L19 5l-1.5 4.8L21 13l-4.6 1.8L15 21l-3-2.6L9 21l-1.4-6.2L3 13l3.5-3.2L5 5l4.6 1.2L12 2zm-3 9.5a1.3 1.3 0 1 0 0 2.6 1.3 1.3 0 0 0 0-2.6zm6 0a1.3 1.3 0 1 0 0 2.6 1.3 1.3 0 0 0 0-2.6zm-3 2.7a1.1 1.1 0 1 0 0 2.2 1.1 1.1 0 0 0 0-2.2z"/></svg>';
    const svgGrubs = '<svg class="op-obj-svg" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 3a3 3 0 1 0 0 6 3 3 0 0 0 0-6zm-6.5 7.5a2.8 2.8 0 1 0 0 5.6 2.8 2.8 0 0 0 0-5.6zm13 0a2.8 2.8 0 1 0 0 5.6 2.8 2.8 0 0 0 0-5.6zM12 13.5c-2.5 0-4.5 1.8-4.5 4.2 0 1.4 1.1 2.3 2.5 2.3h4c1.4 0 2.5-.9 2.5-2.3 0-2.4-2-4.2-4.5-4.2z"/></svg>';
    const fmtObj = (svg, n, sing, plur) => {
      const num = Number(n || 0);
      const lbl = `${num} ${num === 1 ? sing : plur}`;
      return `<span class="op-obj-item" data-tip="${lbl}">${svg}<span>${num}</span></span>`;
    };
    vsStripHtml = `<div class="op-vs-strip">
      <div class="op-obj-side ally">
        ${fmtObj(svgTurret, ts.ally.towers, 'Torre destruida', 'Torres destruidas')}
        ${fmtObj(svgDragon, ts.ally.dragons, 'Dragón', 'Dragones')}
        ${fmtObj(svgBaron, ts.ally.barons, 'Barón Nashor', 'Barones Nashor')}
        ${fmtObj(svgGrubs, ts.ally.hordes, 'Larva del Vacío', 'Larvas del Vacío')}
      </div>
      <div class="op-vs-bars">
        <div class="op-vs-row">
          <span class="op-vs-num ally">${ak}</span>
          <div class="op-vs-track" data-tip="Asesinatos totales del equipo (${ak} vs ${ek})">
            <div class="op-vs-fill-ally" style="width:${kPct}%;"></div>
            <span class="op-vs-lbl">Asesinatos</span>
          </div>
          <span class="op-vs-num enemy">${ek}</span>
        </div>
        <div class="op-vs-row">
          <span class="op-vs-num ally">${fmtK(ag)}</span>
          <div class="op-vs-track" data-tip="Oro total acumulado por equipo (${fmtK(ag)} vs ${fmtK(eg)})">
            <div class="op-vs-fill-ally" style="width:${gPct}%;"></div>
            <span class="op-vs-lbl">Oro Total</span>
          </div>
          <span class="op-vs-num enemy">${fmtK(eg)}</span>
        </div>
      </div>
      <div class="op-obj-side enemy">
        ${fmtObj(svgTurret, ts.enemy.towers, 'Torre destruida', 'Torres destruidas')}
        ${fmtObj(svgDragon, ts.enemy.dragons, 'Dragón', 'Dragones')}
        ${fmtObj(svgBaron, ts.enemy.barons, 'Barón Nashor', 'Barones Nashor')}
        ${fmtObj(svgGrubs, ts.enemy.hordes, 'Larva del Vacío', 'Larvas del Vacío')}
      </div>
    </div>`;
  }

  const allyWin = ts && ts.ally ? ts.ally.win : (g.Resultado === 'V' ? true : (g.Resultado === 'D' ? false : null));
  const enemyWin = allyWin === null ? null : !allyWin;

  const isLiveSnapshotOnly = det.source === 'live_client' || (!ts && allP.every(p => Number(p.damage || 0) === 0));
  const colaStr = String(g.Cola || '').trim();
  const isUnrankedLive = colaStr === 'ARAM' || colaStr === 'Normal';
  const syncHintHtml = isLiveSnapshotOnly
    ? (isUnrankedLive
        ? `<div class="ef-sync-hint">📸 Resumen de partida en vivo (${colaStr}) — registrado desde el cliente local de LoL.</div>`
        : `<div class="ef-sync-hint">⏳ Snapshot temporal de partida en vivo — sincronizando daño, oro y objetivos desde Riot API... <button type="button" class="btn-chip" style="margin-left:8px;padding:2px 8px;font-size:0.72rem;" onclick="event.stopPropagation(); refreshProfileInline();">🔄 Analizar perfil</button></div>`)
    : '';

  // Bloque colapsable 🧩 Análisis de Draft & Composiciones (100% determinista)
  let draftReviewHtml = '';
  const dr = det.draft_review;
  if (dr && dr.ally_comp && dr.enemy_comp) {
    const diagItems = (dr.diagnosis || []).map(txt => `<li>${txt}</li>`).join('');
    let pickBlockHtml = '';
    if (!dr.is_aram && dr.my_champ) {
      const vCls = dr.pick_verdict_cls === 'good' ? 'dr-v-good' : (dr.pick_verdict_cls === 'warn' ? 'dr-v-warn' : 'dr-v-mid');
      const myIco = dr.my_champ_icon ? `<img class="duel-ico" src="${dr.my_champ_icon}" alt="${dr.my_champ}" />` : '';
      const ideals = Array.isArray(dr.ideal_picks) ? dr.ideal_picks : [];
      const idealsHtml = ideals.length
        ? ideals.map(ip => {
            const ic = ip.icon ? `<img class="duel-ico" src="${ip.icon}" alt="${ip.name}" />` : '';
            return `<span class="dr-ideal-chip" data-tip-title="Alternativa ideal · ${String(ip.name || '').replace(/"/g, '&quot;')}" data-tip="${(ip.reason || '').replace(/"/g, '&quot;')}">${ic}<strong>${ip.name}</strong></span>`;
          }).join(' ')
        : '<span class="muted">--</span>';
      const sl = dr.stage_lines || {};
      const stagesHtml = (sl.early || sl.mid || sl.late)
        ? `<div class="dr-stages-grid">
            <div class="dr-stage-item"><span class="dr-st-lbl">${renderStageSvg('early')} Early</span><span>${sl.early || ''}</span></div>
            <div class="dr-stage-item"><span class="dr-st-lbl">${renderStageSvg('mid')} Mid</span><span>${sl.mid || ''}</span></div>
            <div class="dr-stage-item"><span class="dr-st-lbl">${renderStageSvg('late')} Late</span><span>${sl.late || ''}</span></div>
          </div>`
        : '';
      pickBlockHtml = `<div class="dr-pick-row">
        <div class="dr-pick-mine">
          <span class="muted">Tu pick:</span> ${myIco}<strong>${dr.my_champ}</strong>
          <span class="dr-verdict-pill ${vCls}">${dr.pick_verdict || '⚖️ Situacional'}</span>
        </div>
        <div class="dr-pick-ideals">
          <span class="muted">Ideal:</span> ${idealsHtml}
        </div>
      </div>${stagesHtml}`;
    }
    draftReviewHtml = `<details class="dr-card" open>
      <summary class="dr-summary">
        <span class="dr-title">🧩 Análisis de Draft & Composiciones</span>
        <span class="dr-comp-matchup">
          <span class="dr-comp-pill ally">Tu equipo: <strong>${dr.ally_comp}</strong></span>
          <span class="muted">vs</span>
          <span class="dr-comp-pill enemy">Rival: <strong>${dr.enemy_comp}</strong></span>
        </span>
      </summary>
      <div class="dr-body">
        ${pickBlockHtml}
        ${diagItems ? `<ul class="dr-diag-list">${diagItems}</ul>` : ''}
      </div>
    </details>`;
  }

  // Bloque colapsable 🗺️ Mapa de Ubicaciones Post-Partida (solo Grieta del Invocador, nunca ARAM)
  let matchMapHtml = '';
  const mmMap = det.match_map;
  if (!isUnrankedLive && colaStr !== 'ARAM' && mmMap && (Array.isArray(mmMap.deaths) || Array.isArray(mmMap.kills))) {
    const dPts = Array.isArray(mmMap.deaths) ? mmMap.deaths : [];
    const kPts = Array.isArray(mmMap.kills) ? mmMap.kills : [];
    if (dPts.length > 0 || kPts.length > 0) {
      const mapUrl = mmMap.map_url || 'https://ddragon.leagueoflegends.com/cdn/16.24.1/img/map/map11.png';
      const dotsHtml = [
        ...dPts.map(ev => _renderMapDotHtml(ev, 'death')),
        ...kPts.map(ev => _renderMapDotHtml(ev, 'kill')),
      ].join('');
      const halosHtml = dPts.map(ev => _renderMapHaloHtml(ev)).join('');
      matchMapHtml = `<details class="dr-details hm-match-details" onclick="event.stopPropagation()">
        <summary class="dr-summary hm-map-summary">
          <span class="dr-sum-left">🗺️ <strong>Mapa de Ubicaciones</strong></span>
          <span class="dr-sum-right hm-sum-right">
            <span class="hm-pill-d">☠️ ${dPts.length} muertes</span>
            <span class="hm-pill-k">⚔️ ${kPts.length} kills</span>
            <span class="hm-toggle-btn"><span class="hm-lbl-open">Ver mapa ▾</span><span class="hm-lbl-close">Ocultar mapa ▴</span></span>
          </span>
        </summary>
        <div class="hm-match-body">
          <div class="hm-canvas hm-canvas-sm" style="background-image:url('${mapUrl}');">
            <div class="hm-darken"></div>
            ${halosHtml}
            ${dotsHtml}
          </div>
          <div class="hm-match-legend">
            <div class="hm-leg-row"><span class="hm-leg-dot death"></span><strong>Muertes (${dPts.length})</strong> — pasa el mouse sobre cada punto para ver minuto, rival y zona.</div>
            <div class="hm-leg-row"><span class="hm-leg-dot kill"></span><strong>Kills (${kPts.length})</strong> — ubicaciones donde conseguiste asesinatos.</div>
            <div class="hm-leg-note muted">Coordenadas reales de Grieta del Invocador (Match-V5 Timeline).</div>
          </div>
        </div>
      </details>`;
    }
  }

  return `<div class="match-detail-box op-detail-wrap">
    ${verdictBanner}
    ${syncHintHtml}
    ${duelStripHtml}
    ${draftReviewHtml}
    ${matchMapHtml}
    ${renderTeamBlock(det.allies, 'Tu Equipo', allyWin, true)}
    ${vsStripHtml}
    ${renderTeamBlock(det.enemies, 'Equipo Rival', enemyWin, false)}
    ${noteEditor}
  </div>`;
}

function _srCoordPct(x, y) {
  const left = Math.max(2, Math.min(98, (Number(x || 0) / 14870) * 100));
  const top = Math.max(2, Math.min(98, (1 - (Number(y || 0) / 14980)) * 100));
  return { left: left.toFixed(2), top: top.toFixed(2) };
}

function _renderMapHaloHtml(ev) {
  const pos = _srCoordPct(ev.x, ev.y);
  const ph = ev.phase || 'mid';
  return `<span class="hm-halo" data-phase="${ph}" style="left:${pos.left}%;top:${pos.top}%;"></span>`;
}

function _renderMapDotHtml(ev, kind) {
  const pos = _srCoordPct(ev.x, ev.y);
  const ph = ev.phase || 'mid';
  const phLbl = ph === 'early' ? 'Early 0–14m' : (ph === 'mid' ? 'Mid 14–25m' : 'Late 25m+');
  const opp = String(ev.opp || 'Rival').replace(/"/g, '&quot;');
  const zone = String(ev.zone || 'Grieta').replace(/"/g, '&quot;');
  const minTxt = String(ev.min || '0:00');
  if (kind === 'kill') {
    return `<span class="hm-dot hm-dot-kill" data-phase="${ph}" style="left:${pos.left}%;top:${pos.top}%;" data-tip-title="⚔️ Min ${minTxt} · vs. ${opp}" data-tip="Kill en ${zone} (${phLbl})"></span>`;
  }
  return `<span class="hm-dot hm-dot-death" data-phase="${ph}" style="left:${pos.left}%;top:${pos.top}%;" data-tip-title="☠️ Min ${minTxt} · vs. ${opp}" data-tip="Muerte en ${zone} (${phLbl})"></span>`;
}

let _deathMapPhase = 'all';
function setDeathMapPhase(phase) {
  _deathMapPhase = phase || 'all';
  document.querySelectorAll('#dash-death-map-pills .hm-filter-btn').forEach(btn => {
    btn.classList.toggle('active', btn.getAttribute('data-phase') === _deathMapPhase);
  });
  document.querySelectorAll('#dash-death-map-canvas .hm-dot, #dash-death-map-canvas .hm-halo').forEach(el => {
    const show = _deathMapPhase === 'all' || el.getAttribute('data-phase') === _deathMapPhase;
    el.classList.toggle('hidden', !show);
  });
}

function setList(elId, items) {
  const el = document.getElementById(elId);
  if (!el) return;
  el.innerHTML = '';
  (items || []).forEach(txt => {
    const li = document.createElement('li');
    li.textContent = txt;
    el.appendChild(li);
  });
}

let _draftPreview = null;
let _cpExtraOpen = false;
let _lastCpPicks = { safe: '', counter: '', flex: '' };

function toggleCpExtraOptions() {
  _cpExtraOpen = !_cpExtraOpen;
  const listEl = document.getElementById('cp-extra-list');
  const btn = document.getElementById('btn-cp-more');
  if (listEl) listEl.classList.toggle('hidden', !_cpExtraOpen);
  if (btn) btn.textContent = _cpExtraOpen ? '▴ Ocultar opciones extra' : '▾ Ver más opciones (+3)';
}

function previewDraftOption(slot) {
  const champ = _lastCpPicks[slot];
  if (champ) previewDraftChamp(champ);
}

async function previewDraftChamp(champName) {
  if (!champName) return;
  try {
    const res = await fetch(`/api/preview-champ?champ=${encodeURIComponent(champName)}`);
    const j = await res.json().catch(() => ({}));
    if (res.ok && j.ok && j.advice) {
      _draftPreview = { champ: j.champ || champName, advice: j.advice };
      fetchState();
    }
  } catch (e) {}
}

function clearDraftPreview() {
  _draftPreview = null;
  fetchState();
}

function renderChampSelect(data) {
  window._lastCsDataPayload = data;
  const cs = data.champ_select || {};
  const cp = data.draft_counterpick;
  const ban = data.ban_recommendation;

  // Cabecera visible de ROL DETECTADO + Rival directo
  const roleLabel = (cs.my_role_label || (ban && ban.role) || 'ADC').toUpperCase();
  const isAramCs = Boolean(cs.is_aram || (cs.game_mode && String(cs.game_mode).toUpperCase() === 'ARAM'));
  if (cs.my_champ_locked || isAramCs) {
    _draftPreview = null;
  }
  const isPreviewing = Boolean(_draftPreview && _draftPreview.advice && !cs.my_champ_locked && !isAramCs);
  const adv = isPreviewing ? _draftPreview.advice : data.champ_select_advice;
  const activeChampDisplay = isPreviewing ? _draftPreview.champ : (cs.my_champ || 'Eligiendo...');

  const prevBanner = document.getElementById('cs-preview-banner');
  const prevText = document.getElementById('cs-preview-text');
  if (prevBanner) {
    prevBanner.classList.toggle('hidden', !isPreviewing);
    if (isPreviewing && prevText) {
      const realPick = (cs.my_champ && cs.my_champ !== 'Sin elegir') ? ` (tu pick actual en LoL: ${cs.my_champ})` : '';
      prevText.textContent = `👁️ Previsualizando: ${_draftPreview.champ}${realPick}`;
    }
  }
  const roleEl = document.getElementById('cs-detected-role');
  if (roleEl) roleEl.textContent = isAramCs ? '❄️ MODO ARAM' : `ROL DETECTADO: ${roleLabel}`;
  const oppEl = document.getElementById('cs-direct-opponent');
  if (oppEl) {
    oppEl.textContent = isAramCs
      ? 'Enfocado en Runas, Hechizos, Habilidades e Item Set de tu campeón'
      : (cs.direct_opponent
        ? `Rival directo probable: ${cs.direct_opponent}`
        : 'Rival directo: esperando picks enemigos...');
  }

  // Mostrar banner rojo de BAN RECOMENDADO mientras sea fase de BAN y aún no banee (oculto en ARAM)
  const banCard = document.getElementById('cs-ban-card');
  if (banCard && !isAramCs && ban && cs.is_ban_phase && !cs.my_ban_completed) {
    banCard.classList.remove('hidden');
    const banImg = ban.primary_icon ? `<img class="champ-icon-sm" src="${ban.primary_icon}" alt="${ban.primary}" /> ` : '';
    const banPrimEl = document.getElementById('ban-primary');
    banPrimEl.innerHTML = `${banImg}Banea ${ban.primary}`;
    banPrimEl.setAttribute('data-tip-title', `Ban recomendado: ${ban.primary}`);
    banPrimEl.setAttribute('data-tip', ban.reason || 'Prioriza tu peor matchup personal o el counter más peligroso de tu campeón/rol.');
    const banAltEl = document.getElementById('ban-alt');
    banAltEl.textContent = ban.alt ? `(Alt: ${ban.alt})` : '';
    if (ban.alt) {
      banAltEl.setAttribute('data-tip-title', `Ban alternativo: ${ban.alt}`);
      banAltEl.setAttribute('data-tip', 'Segunda opción recomendada si tu equipo o el rival ya bloquearon el ban principal.');
    } else {
      banAltEl.removeAttribute('data-tip-title');
      banAltEl.removeAttribute('data-tip');
    }
    document.getElementById('ban-reason').textContent = ban.reason;
  } else if (banCard) {
    banCard.classList.add('hidden');
  }

  // Advertencia si pre-seleccionó un Pick frío (oculto en ARAM)
  const coldCard = document.getElementById('cs-cold-warning');
  if (coldCard && !isAramCs && cp && cp.cold_warning) {
    coldCard.classList.remove('hidden');
    document.getElementById('cs-cold-warning-text').textContent = cp.cold_warning;
  } else if (coldCard) {
    coldCard.classList.add('hidden');
  }

  // Mostrar 3 tarjetas principales (Segura + Counter/Blind + Flex) + botón colapsable (+3) (oculto en ARAM)
  const cpCard = document.getElementById('cs-counterpick-card');
  const cpBar = document.getElementById('cs-draft-collapsed-bar');
  const isLockedWithDraft = Boolean(!isAramCs && cp && cs.my_champ_locked);
  if (cpBar) cpBar.classList.toggle('hidden', !isLockedWithDraft);
  if (cpCard && !isAramCs && cp && (!cs.my_champ_locked || _csDraftForceOpen)) {
    cpCard.classList.remove('hidden');
    const safe = cp.safe_option || { pick: cp.pick, reason: cp.reason };
    const counter = cp.counter_option || { pick: '--', reason: '', tag: '⚔️ Counter (Anti-Rival)' };
    const flex = cp.flex_option || { pick: cp.alt || '--', reason: '' };
    _lastCpPicks = {
      safe: safe.pick || '',
      counter: counter.pick || '',
      flex: flex.pick || '',
    };
    document.getElementById('cp-team-needs').textContent = cp.team_summary || 'Composición balanceada';
    const qfEl = document.getElementById('cp-queue-focus');
    if (qfEl) {
      if (cp.queue_focus_label) {
        qfEl.textContent = cp.queue_focus_label;
        qfEl.classList.remove('hidden', 'is-solo', 'is-flex');
        qfEl.classList.add(cp.queue_focus === 'flex' ? 'is-flex' : 'is-solo');
        qfEl.setAttribute('data-tip-title', cp.queue_focus === 'flex' ? 'Flexible · Enfoque de equipo' : 'SoloQ · Enfoque individual');
        qfEl.setAttribute('data-tip', cp.queue_focus === 'flex'
          ? 'En Flexible prioriza sinergia de equipo, engage/peel coordinado y respuesta estructural al draft enemigo.'
          : 'En Solo/Dúo prioriza capacidad 1v9, ventaja individual de línea y tu dominio personal.');
      } else {
        qfEl.classList.add('hidden');
      }
    }
    const pm5Wrap = document.getElementById('cp-premade5-wrap');
    const pm5Chk = document.getElementById('cp-premade5-chk');
    if (pm5Wrap && pm5Chk) {
      const showPm5 = Boolean(cp.is_flex_queue || cp.queue_focus === 'flex');
      pm5Wrap.classList.toggle('hidden', !showPm5);
      pm5Chk.checked = Boolean(cp.premade_5);
    }

    const meterEl = document.getElementById('cp-comp-meter');
    if (meterEl && Array.isArray(cp.comp_meter)) {
      const compDesc = {
        ad: 'Daño Físico (AD) para presionar objetivos y obligar al rival a comprar Armadura.',
        ap: 'Daño Mágico (AP) para evitar que el rival acumule solo Armadura barata.',
        frontline: 'Frontline / Aguante para absorber daño y abrir espacio en teamfights.',
        cc: 'Control de Masas (CC) para iniciar peleas, hacer peel o frenar asesinos.',
      };
      meterEl.innerHTML = cp.comp_meter
        .map(m => {
          const k = String(m.label || '').trim().toLowerCase();
          const base = compDesc[k] || `Elemento táctico (${m.label}) de la composición aliada.`;
          const stTxt = m.ok ? 'Ya cubierto en tu equipo.' : 'Falta en tu equipo — prioriza cubrirlo si encaja con tu pool.';
          return `<span class="comp-pill ${m.ok ? 'ok' : 'miss'}" data-tip-title="Composición · ${m.label}" data-tip="${base} ${stTxt}">${m.ok ? '✓' : '!'} ${m.label}</span>`;
        })
        .join('');
    }

    // Sincronizar switch Auto al fijar + toast de auto-aplicación en Champ Select
    const autoChk = document.getElementById('cs-auto-lock-chk');
    if (autoChk && data.preferences) {
      autoChk.checked = Boolean(data.preferences.auto_apply_on_lock);
    }
    if (data.auto_apply_toast && data.auto_apply_toast.id && data.auto_apply_toast.id !== _lastSeenAutoToastId) {
      _lastSeenAutoToastId = data.auto_apply_toast.id;
      showEfToast(data.auto_apply_toast.msg, false);
    }

    // Barra visual compacta: «Distribución estimada de daño» (coherencia 100% entre barra y texto, sin inventar datos)
    const allyDmgEl = document.getElementById('cp-ally-dmg-bar');
    const adm = cp.ally_damage_mix;
    if (allyDmgEl && adm && adm.count > 0) {
      const unkPct = Number(adm.unknown_pct) || 0;
      const numParts = [];
      if (adm.phys_pct > 0) numParts.push(`<span class="adm-n-phys">${adm.phys_pct}% Fís</span>`);
      if (adm.magic_pct > 0) numParts.push(`<span class="adm-n-magic">${adm.magic_pct}% Mág</span>`);
      if (adm.true_pct > 0) numParts.push(`<span class="adm-n-true">${adm.true_pct}% Verd</span>`);
      if (unkPct > 0) numParts.push(`<span class="adm-n-unk">${unkPct}% Sin datos</span>`);
      const tipParts = [];
      if (adm.phys_pct > 0) tipParts.push(`${adm.phys_pct}% Físico`);
      if (adm.magic_pct > 0) tipParts.push(`${adm.magic_pct}% Mágico`);
      if (adm.true_pct > 0) tipParts.push(`${adm.true_pct}% Verdadero`);
      if (unkPct > 0) tipParts.push(`${unkPct}% Sin perfil`);
      const warnNote = adm.warning ? ` ${adm.warning}.` : '';
      const modelNote = adm.model_note ? ` ${adm.model_note}` : '';
      const tipBody = `Distribución estimada (${adm.known_count || adm.count}/${adm.count} aliados): ${tipParts.join(' · ')}.${warnNote}${modelNote}`;
      allyDmgEl.classList.remove('hidden');
      allyDmgEl.setAttribute('data-tip-title', 'Distribución estimada de daño');
      allyDmgEl.setAttribute('data-tip', tipBody);
      allyDmgEl.innerHTML = `
        <span class="adm-lbl">Daño est.:</span>
        <span class="adm-track">
          <span class="adm-seg adm-phys" style="width:${adm.phys_pct}%"></span>
          <span class="adm-seg adm-magic" style="width:${adm.magic_pct}%"></span>
          <span class="adm-seg adm-true" style="width:${adm.true_pct}%"></span>
          ${unkPct > 0 ? `<span class="adm-seg adm-unk" style="width:${unkPct}%"></span>` : ''}
        </span>
        <span class="adm-nums">${numParts.join(' · ')}</span>
      `;
    } else if (allyDmgEl) {
      allyDmgEl.classList.add('hidden');
    }

    // Sincronizar estado activo de pestañas ⭐ Tus Mains | ✨ Ideales del Rol
    const tabMainsBtn = document.getElementById('cp-tab-mains');
    const tabIdealsBtn = document.getElementById('cp-tab-ideals');
    if (tabMainsBtn) tabMainsBtn.classList.toggle('active', _draftTab === 'mains');
    if (tabIdealsBtn) tabIdealsBtn.classList.toggle('active', _draftTab === 'ideals');

    const idealsNoteEl = document.getElementById('cp-ideals-note');
    const mainsEmptyEl = document.getElementById('cp-mains-empty');
    const optsGridEl = document.getElementById('cp-options-grid');
    const moreBarEl = document.getElementById('cp-more-bar');

    const renderScore = (scoreId, barsId, opt) => {
      const sEl = document.getElementById(scoreId);
      if (sEl && opt && opt.score) {
        const g = opt.grade || 'A';
        sEl.textContent = `${g} · ${opt.score}`;
        sEl.className = 'draft-grade ' + (g.startsWith('S') ? 'grade-s' : (g === 'A' ? 'grade-a' : 'grade-b'));
        sEl.setAttribute('data-tip-title', `Nota de encaje en el draft (${g} · ${opt.score}/100)`);
        sEl.setAttribute('data-tip', 'Evalúa qué tan bien encaja el pick por Counter y Sinergia (separado de tu Dominio personal).');
      }
      const bEl = document.getElementById(barsId);
      if (bEl && opt && Array.isArray(opt.factors)) {
        const factorDesc = {
          counter: 'Ventaja de enfrentamiento frente a los campeones enemigos revelados en este draft.',
          sinergia: 'Qué tan bien encaja el pick con tus aliados (balance AD/AP, frontline, CC y combo).',
          dominio: 'Tu experiencia y rendimiento personal con este campeón en tus partidas recientes.',
        };
        bEl.innerHTML = opt.factors.map(f => {
          const v = Math.max(0, Math.min(100, Number(f.val) || 0));
          const col = v >= 85 ? '#2ecc71' : (v >= 70 ? '#5383e8' : '#e84057');
          const fk = String(f.label || '').trim().toLowerCase();
          const confTxt = f.confidence ? String(f.confidence) : '';
          const gNum = Number(f.games || 0);
          const gSuffix = gNum > 0 ? ` · ${gNum}p` : '';
          const tipTitle = confTxt ? `${f.label} · ${v}/100 (${confTxt}${gSuffix})` : `${f.label} · ${v}/100`;
          const fDesc = fk === 'dominio' && confTxt
            ? (f.verified
              ? `Estimación respaldada por historial sólido (${gNum} partidas recientes en este rol).`
              : (f.proven
                ? `Estimación con muestra media (${gNum} partidas recientes en este rol).`
                : `Estimación conservadora (${confTxt}): requiere más partidas recientes en este rol para ganar confianza.`))
            : (factorDesc[fk] || `Puntuación de ${f.label} para este campeón en el draft actual.`);
          return `<div class="dbar-item" data-tip-title="${tipTitle}" data-tip="${fDesc}">
            <div class="dbar-top"><span>${f.label}</span><span>${v}</span></div>
            <div class="dbar-track"><div class="dbar-fill" style="width:${v}%;background:${col};"></div></div>
          </div>`;
        }).join('');
      }
    };

    const userMains = Array.isArray(cp.user_mains_ranking) ? cp.user_mains_ranking : [];
    const showMainsTab = _draftTab === 'mains';
    if (idealsNoteEl) {
      idealsNoteEl.textContent = `✨ ${cp.ideals_note || 'Recomendados por el draft — úsalos solo si sabes jugarlos.'}`;
      idealsNoteEl.classList.toggle('hidden', showMainsTab);
    }

    const cardSafe = document.getElementById('cp-card-safe');
    const cardCounter = document.getElementById('cp-card-counter');
    const cardFlex = document.getElementById('cp-card-flex');

    if (showMainsTab && userMains.length === 0) {
      if (mainsEmptyEl) {
        mainsEmptyEl.classList.remove('hidden');
        mainsEmptyEl.innerHTML = `
          <span>${cp.user_mains_empty_msg || 'Aún no tenemos suficiente historial tuyo en este rol. Revisa ✨ Ideales del Rol o agrega tus mains en ⚙️ Configuración.'}</span>
          <button type="button" class="btn-chip" onclick="selectDraftTab('ideals')">Ver ✨ Ideales del Rol</button>
        `;
      }
      if (optsGridEl) optsGridEl.classList.add('hidden');
      if (moreBarEl) moreBarEl.classList.add('hidden');
      const extraListClr = document.getElementById('cp-extra-list');
      if (extraListClr) extraListClr.classList.add('hidden');
    } else {
      if (mainsEmptyEl) mainsEmptyEl.classList.add('hidden');
      if (optsGridEl) optsGridEl.classList.remove('hidden');
      if (moreBarEl) moreBarEl.classList.remove('hidden');

      const slot0 = showMainsTab ? userMains[0] : safe;
      const slot1 = showMainsTab ? (userMains[1] || null) : counter;
      const slot2 = showMainsTab ? (userMains[2] || null) : flex;
      const extrasSrc = showMainsTab ? userMains.slice(3) : (Array.isArray(cp.extra_options) ? cp.extra_options : []);

      _lastCpPicks = {
        safe: (slot0 && slot0.pick) || '',
        counter: (slot1 && slot1.pick) || '',
        flex: (slot2 && slot2.pick) || '',
      };

      const renderSlotCard = (cardEl, slotObj, lblId, scoreId, barsId, pickId, statId, reasonId, defaultTag, showRoleOnPick = false) => {
        if (!cardEl) return;
        if (!slotObj || !slotObj.pick) {
          cardEl.classList.add('hidden');
          return;
        }
        cardEl.classList.remove('hidden');
        renderScore(scoreId, barsId, slotObj);
        const lblEl = document.getElementById(lblId);
        if (lblEl) lblEl.textContent = slotObj.tag || defaultTag;
        const img = slotObj.icon ? `<img class="champ-icon-sm" src="${slotObj.icon}" alt="${slotObj.pick}" /> ` : '';
        const pickEl = document.getElementById(pickId);
        if (pickEl) pickEl.innerHTML = `${img}${slotObj.pick}`;
        if (showRoleOnPick) {
          const rEl = document.getElementById('cp-role');
          if (rEl) rEl.textContent = `(${cp.role})`;
        }
        const statEl = document.getElementById(statId);
        if (statEl) {
          const stTxt = String(slotObj.stat_line || '').trim();
          const dc = slotObj.dominion_confidence || null;
          let confHtml = '';
          if (dc && dc.label) {
            const tierCls = dc.verified ? 'conf-high' : (dc.tier === 'medium' ? 'conf-med' : 'conf-low');
            const pref = dc.verified ? '✓ ' : '';
            confHtml = `<span class="cp-conf-pill ${tierCls}">${pref}${dc.label}</span>`;
          }
          const coldHtml = (showMainsTab && slotObj.is_cold)
            ? ' <span class="cp-cold-pill" data-tip-title="Pick frío" data-tip="Bajo rendimiento reciente en este rol; conviene priorizar tus opciones mejor posicionadas.">⚠️ Pick frío</span>'
            : '';
          const sep = stTxt && confHtml ? ' · ' : '';
          statEl.innerHTML = `${stTxt}${sep}${confHtml}${coldHtml}`;
          statEl.classList.toggle('hidden', !stTxt && !confHtml && !coldHtml);
        }
        const rsnEl = document.getElementById(reasonId);
        if (rsnEl) rsnEl.textContent = slotObj.reason || '';
      };

      renderSlotCard(cardSafe, slot0, 'cp-safe-label', 'cp-safe-score', 'cp-safe-bars', 'cp-safe-pick', 'cp-safe-stat', 'cp-safe-reason', '⚖️ Punto Medio / Segura', true);
      renderSlotCard(cardCounter, slot1, 'cp-counter-label', 'cp-counter-score', 'cp-counter-bars', 'cp-counter-pick', 'cp-counter-stat', 'cp-counter-reason', '👑 Carrileo Independiente (1v9 / Counter)', false);
      renderSlotCard(cardFlex, slot2, 'cp-flex-label', 'cp-flex-score', 'cp-flex-bars', 'cp-flex-pick', 'cp-flex-stat', 'cp-flex-reason', '🤝 Sinergia de Equipo', false);

      const prevName = isPreviewing ? String(_draftPreview.champ || '').toLowerCase() : '';
      const markPrev = (id, name) => {
        const el = document.getElementById(id);
        if (el) el.classList.toggle('is-previewing', Boolean(prevName && String(name || '').toLowerCase() === prevName));
      };
      markPrev('cp-card-safe', _lastCpPicks.safe);
      markPrev('cp-card-counter', _lastCpPicks.counter);
      markPrev('cp-card-flex', _lastCpPicks.flex);

      // Opciones extra colapsables (#4+ en Tus Mains o +3 en Ideales)
      const extraList = document.getElementById('cp-extra-list');
      const moreBtn = document.getElementById('btn-cp-more');
      const extras = extrasSrc;
      if (moreBtn) {
        moreBtn.classList.toggle('hidden', extras.length === 0);
        moreBtn.textContent = _cpExtraOpen ? '▴ Ocultar opciones extra' : `▾ Ver más opciones (+${extras.length})`;
      }
      if (extraList) {
        extraList.classList.toggle('hidden', !_cpExtraOpen || extras.length === 0);
        extraList.innerHTML = extras.map(ex => {
          const g = ex.grade || 'A';
          const gCls = g.startsWith('S') ? 'grade-s' : (g === 'A' ? 'grade-a' : 'grade-b');
          const img = ex.icon ? `<img class="champ-icon-xs" style="margin-right:0;" src="${ex.icon}" alt="${ex.pick}" />` : '';
          const isSel = prevName && String(ex.pick || '').toLowerCase() === prevName ? ' is-previewing' : '';
          const safeArg = String(ex.pick || '').replace(/'/g, "\\'");
          const stExtra = showMainsTab && ex.stat_line ? `<span class="cp-extra-stat">${ex.stat_line}</span>` : '';
          return `<div class="cp-extra-row${isSel}" onclick="previewDraftChamp('${safeArg}')">
            <div class="cp-extra-left">
              ${img}
              <strong>${ex.pick}</strong>
              <span class="draft-grade ${gCls}" style="font-size:0.68rem;padding:1px 6px;" data-tip-title="Nota global de Draft (${g})" data-tip="Calificación de esta alternativa combinando Counter, Sinergia y Dominio.">${g}</span>
              <span class="cp-extra-tag">${ex.tag || 'Alternativa'}</span>
              ${stExtra}
            </div>
            <div class="cp-extra-reason">${ex.reason || ''}</div>
          </div>`;
        }).join('');
      }
    }
  } else if (cpCard) {
    cpCard.classList.add('hidden');
  }

  const champBadgeEl = document.getElementById('cs-champ-badge');
  if (adv && adv.champ_icon) {
    champBadgeEl.innerHTML = `<span class="champ-badge-inner"><img class="champ-icon-sm" src="${adv.champ_icon}" alt="${activeChampDisplay}" />${activeChampDisplay}</span>`;
  } else {
    champBadgeEl.textContent = activeChampDisplay;
  }

  const csEnemiesEl = document.getElementById('cs-enemies');
  const csEnemiesWrap = document.getElementById('cs-enemies-wrap');
  const enemyIconSrc = (adv && Array.isArray(adv.enemy_icons) && adv.enemy_icons.length)
    ? adv.enemy_icons
    : (Array.isArray(cs.enemy_icons) && cs.enemy_icons.length ? cs.enemy_icons : null);
  const hasEnemyNames = Boolean(cs.enemies && cs.enemies.length);
  if (isAramCs || (!enemyIconSrc && !hasEnemyNames)) {
    if (csEnemiesWrap) csEnemiesWrap.classList.add('hidden');
  } else {
    if (csEnemiesWrap) csEnemiesWrap.classList.remove('hidden');
    if (enemyIconSrc) {
      csEnemiesEl.innerHTML = `<span class="enemy-chips-row">${enemyIconSrc.map(en => {
        const img = en.icon ? `<img class="champ-icon-xs" style="margin-right:0;" src="${en.icon}" alt="${en.name}" />` : '';
        const enName = String(en.name || '').replace(/"/g, '&quot;');
        return `<span class="enemy-chip" data-tip-title="Rival en Draft · ${enName}" data-tip="Campeón ya revelado en el equipo enemigo; EloForge adapta runas, hechizos y counters a este draft.">${img}${en.name}</span>`;
      }).join('')}</span>`;
    } else {
      csEnemiesEl.textContent = cs.enemies.join(', ');
    }
  }

  // Misión 2026 siempre acorde al rol real del lobby actual (incluso en Sin elegir)
  const activeRoleQuest = (adv && adv.role_quest) ? adv.role_quest : (cs.role_quest || null);
  const csQuest = document.getElementById('cs-role-quest');
  if (csQuest && !isAramCs && activeRoleQuest) {
    csQuest.classList.remove('hidden');
    csQuest.textContent = activeRoleQuest.badge;
    csQuest.removeAttribute('title');
    csQuest.setAttribute('data-tip-title', activeRoleQuest.badge || 'Misión de Rol 2026');
    csQuest.setAttribute('data-tip', activeRoleQuest.reward || 'Recompensa de misión de rol de la Temporada 2026.');
  } else if (csQuest) {
    csQuest.classList.add('hidden');
  }

  // Habilitar/ocultar botones LCU de Champ Select: solo activos cuando hay campeón elegido o previsualizado
  const lcuBtnTips = {
    'btn-apply-all': {
      t: 'Aplicar todo en LoL',
      on: 'Aplica en 1 clic Runas, Hechizos (respetando tu tecla de Destello) e Item Set sin borrar tus otros sets.',
      off: 'Deshabilitado en Sin elegir: pre-selecciona un campeón en LoL o haz clic en una recomendación para habilitarlo.',
    },
    'btn-apply-spells': {
      t: 'Aplicar Hechizos en LoL',
      on: 'Aplica los hechizos recomendados en tu cliente de LoL respetando tu tecla de Destello.',
      off: 'Deshabilitado en Sin elegir: pre-selecciona un campeón en LoL o haz clic en una recomendación para habilitarlo.',
    },
    'btn-apply-runes': {
      t: 'Aplicar Runas en LoL',
      on: 'Envía esta página de runas (primaria, secundaria y fragmentos) directo a tu cliente de LoL vía LCU.',
      off: 'Deshabilitado en Sin elegir: pre-selecciona un campeón en LoL o haz clic en una recomendación para habilitarlo.',
    },
    'btn-cs-apply-itemset': {
      t: 'Exportar Item Set',
      on: "Guarda la build recomendada como '[EloForge] Build actual' en la tienda de LoL antes de entrar a carga.",
      off: 'Deshabilitado en Sin elegir: pre-selecciona un campeón en LoL o haz clic en una recomendación para habilitarlo.',
    },
  };
  ['btn-apply-all', 'btn-apply-spells', 'btn-apply-runes', 'btn-cs-apply-itemset'].forEach(bid => {
    const bEl = document.getElementById(bid);
    if (bEl) {
      bEl.disabled = !adv;
      const cfg = lcuBtnTips[bid];
      if (cfg) {
        bEl.setAttribute('data-tip-title', cfg.t);
        bEl.setAttribute('data-tip', adv ? cfg.on : cfg.off);
      }
    }
  });

  if (!adv) {
    document.getElementById('cs-role-badge').textContent = isAramCs ? '❄️ ARAM' : formatRoleLabel(cs.my_role_label || cs.my_role || '--');
    document.getElementById('cs-summoner').textContent = 'Pre-selecciona tu campeón';
    document.getElementById('cs-summoner-reason').textContent = 'Las runas, habilidades y hechizos aparecerán al instante.';
    setList('cs-plan', ['Pre-selecciona o fija tu campeón en LoL (o haz clic en una recomendación arriba) para ver el plan de línea Nivel 1–3.']);

    // Limpiar cualquier resto de Demo o partida anterior en la columna derecha e izquierda
    const csSupEvoClr = document.getElementById('cs-support-evo');
    if (csSupEvoClr) { csSupEvoClr.classList.add('hidden'); csSupEvoClr.innerHTML = ''; }
    const csNoteClr = document.getElementById('cs-plan-coach-note');
    if (csNoteClr) { csNoteClr.classList.add('hidden'); csNoteClr.textContent = ''; }
    const rvBar = document.getElementById('rune-variant-switcher');
    if (rvBar) { rvBar.classList.add('hidden'); rvBar.innerHTML = ''; }
    const rvSub = document.getElementById('rune-variant-sub');
    if (rvSub) { rvSub.classList.add('hidden'); rvSub.textContent = ''; }
    const rMat = document.getElementById('rune-matrix-wrap');
    if (rMat) {
      rMat.innerHTML = '<div class="muted" style="padding:18px 12px;text-align:center;font-size:0.82rem;">Pre-selecciona tu campeón en LoL o haz clic en una recomendación del Draft para previsualizar sus runas y orden de habilidades.</div>';
    }
    const skGrid = document.getElementById('skill-grid');
    if (skGrid) skGrid.innerHTML = '';
    const skMax = document.getElementById('skill-max');
    if (skMax) skMax.textContent = '--';

    // Mostrar Counters puros del rol contra los enemigos revelados (o Blind Picks si hay 0 enemigos)
    const cCard = document.getElementById('cs-counters-card');
    const cTitle = document.getElementById('cs-counters-title');
    const cSub = document.getElementById('cs-counters-sub');
    const cBody = document.getElementById('cs-counters-body');
    const pp = cs.prepick_counters;
    if (cCard && !isAramCs && pp && Array.isArray(pp.picks) && pp.picks.length) {
      cCard.classList.remove('hidden');
      if (cTitle) cTitle.textContent = pp.title || 'Counters puros del rol';
      if (cSub) cSub.textContent = pp.subtitle || '';
      if (cBody) {
        cBody.innerHTML = `<div class="counter-group strong">
          <div class="counter-group-title">${pp.mode === 'counter' ? '▲ Mejores respuestas puras del rol' : '🛡️ Blind Picks seguros del rol'}</div>
          <div class="counter-row">${pp.picks.map(pk => {
            const safeArg = String(pk.name || '').replace(/'/g, "\\'");
            const hitCls = pk.in_draft ? ' hit-strong' : '';
            const hitTag = pk.in_draft ? `<span class="counter-hit-badge strong">✓ COUNTER</span>` : '';
            const tipTxt = pk.hits && pk.hits.length ? `Counter directo contra ${pk.hits.join(', ')} — clic para previsualizar` : 'Clic para previsualizar Runas, Habilidades y Matchups';
            return `<div class="counter-item${hitCls}" style="cursor:pointer;" onclick="previewDraftChamp('${safeArg}')" data-tip-title="${pk.name}" data-tip="${tipTxt}">
              ${pk.icon ? `<img class="counter-ava" src="${pk.icon}" alt="${pk.name}" loading="lazy" />` : ''}
              <span class="counter-name">${pk.name}</span>
              ${hitTag}
            </div>`;
          }).join('')}</div>
        </div>`;
      }
    } else if (cCard) {
      cCard.classList.add('hidden');
    }
    return;
  }

  document.getElementById('cs-role-badge').textContent = isAramCs ? '❄️ ARAM' : formatRoleLabel(adv.role);
  const sumEl = document.getElementById('cs-summoner');
  if (Array.isArray(adv.summoner_icons) && adv.summoner_icons.length) {
    const imgs = adv.summoner_icons
      .filter(s => s.icon)
      .map(s => `<img class="spell-icon" src="${s.icon}" alt="${s.name}" />`)
      .join('');
    sumEl.innerHTML = `<div class="spell-row">${imgs}<span>${adv.summoner.hechizo}</span></div>`;
  } else {
    sumEl.textContent = adv.summoner.hechizo;
  }
  document.getElementById('cs-summoner-reason').textContent = adv.summoner.razon;
  const csSupEvo = document.getElementById('cs-support-evo');
  if (csSupEvo) {
    if (adv.support_evolution) {
      csSupEvo.classList.remove('hidden');
      csSupEvo.innerHTML = renderSupportEvoHtml(adv.support_evolution);
    } else {
      csSupEvo.classList.add('hidden');
      csSupEvo.innerHTML = '';
    }
  }
  setList('cs-plan', adv.plan_lvl_1_3);

  if (adv.skill_order) {
    const smEl = document.getElementById('skill-max');
    const slEl = document.getElementById('skill-lvl13');
    if (smEl) smEl.textContent = adv.skill_order.max || '--';
    if (slEl && Array.isArray(adv.skill_order.lvl13)) {
      const l = adv.skill_order.lvl13;
      slEl.textContent = `Lvl 1: ${l[0]} · Lvl 2: ${l[1]} · Lvl 3: ${l[2]}`;
    }
    renderSkillGrid(adv.skill_order.max, adv.skill_order.lvl13);
  }

  const r = adv.runes;
  if (_lastCsChamp !== (adv.champ || '')) {
    _lastCsChamp = adv.champ || '';
    selectedRuneVariant = 'standard';
  }
  _latestRuneVariants = Array.isArray(adv.rune_variants) ? adv.rune_variants : [];
  renderRuneVariantBarAndBoard(adv.rune_matrix, adv.synergy_note || '');

  const ri = adv.rune_icons || {};
  document.getElementById('rune-primary-tree').innerHTML = ri.primaria
    ? `<div class="rune-row"><img class="rune-tree-icon" src="${ri.primaria}" alt="${r.primaria}" /><span>${r.primaria}</span></div>`
    : r.primaria;
  document.getElementById('rune-keystone').innerHTML = ri.clave
    ? `<div class="rune-row"><img class="rune-keystone-icon" src="${ri.clave}" alt="${r.clave}" /><span>${r.clave}</span></div>`
    : r.clave;
  const setIconList = (elId, arr, imgClass) => {
    const el = document.getElementById(elId);
    if (!el) return;
    el.innerHTML = (arr || []).map(it => {
      const img = it.icon ? `<img class="${imgClass}" src="${it.icon}" alt="${it.name}" />` : '';
      return `<li class="rune-row" style="list-style:none;">${img}<span>${it.name}</span></li>`;
    }).join('');
  };
  if (Array.isArray(ri.menores_primarias) && ri.menores_primarias.length) {
    setIconList('rune-primary-list', ri.menores_primarias, 'rune-minor-icon');
  } else {
    setList('rune-primary-list', r.menores_primarias);
  }
  document.getElementById('rune-secondary-tree').innerHTML = ri.secundaria
    ? `<div class="rune-row"><img class="rune-tree-icon" src="${ri.secundaria}" alt="${r.secundaria}" /><span>${r.secundaria}</span></div>`
    : r.secundaria;
  if (Array.isArray(ri.menores_secundarias) && ri.menores_secundarias.length) {
    setIconList('rune-secondary-list', ri.menores_secundarias, 'rune-minor-icon');
  } else {
    setList('rune-secondary-list', r.menores_secundarias);
  }
  if (Array.isArray(ri.fragmentos) && ri.fragmentos.length) {
    setIconList('rune-shards', ri.fragmentos, 'shard-icon');
  } else {
    setList('rune-shards', r.fragmentos);
  }

  const noteEl = document.getElementById('cs-plan-coach-note');
  const csTip = String(adv.gemini_tip || '').trim();
  if (noteEl) {
    if (csTip.length >= 12) {
      noteEl.textContent = `⚒️ ${csTip}`;
      noteEl.classList.remove('hidden');
    } else {
      noteEl.textContent = '';
      noteEl.classList.add('hidden');
    }
  }

  // Panel Visual de Counters Compacto dentro de la columna izquierda (oculto en ARAM)
  const ctCard = document.getElementById('cs-counters-card');
  const ctTitle = document.getElementById('cs-counters-title');
  const ctSub = document.getElementById('cs-counters-sub');
  const ctBody = document.getElementById('cs-counters-body');
  const ct = adv.counters;
  if (ctCard && ctBody && !isAramCs && ct && (Array.isArray(ct.left) || Array.isArray(ct.weak))) {
    ctCard.classList.remove('hidden');
    if (ctTitle) ctTitle.textContent = ct.title || `${ct.champ || adv.champ || 'Campeón'} · Counters y Matchups`;
    if (ctSub) ctSub.textContent = ct.subtitle || 'Enemigos en tu draft se resaltan';
    const renderCol = (list, type, label) => {
      const itemsHtml = (list || []).slice(0, 5).map(c => {
        const hitCls = c.in_draft ? (type === 'weak' ? 'hit-weak' : 'hit-strong') : '';
        const badge = c.in_draft
          ? `<span class="counter-hit-tag ${type}" data-tip-title="${type === 'weak' ? '⚠ Amenaza en Draft' : '✓ Ventaja en Draft'}" data-tip="${type === 'weak' ? `${c.name} ya fue pickeado por el rival y tiene ventaja contra tu campeón.` : `${c.name} ya fue pickeado por el rival y tu campeón tiene ventaja sobre él.`}">${type === 'weak' ? '⚠ DRAFT' : '✓ DRAFT'}</span>`
          : '';
        const ava = c.icon ? `<img class="counter-ava" src="${c.icon}" alt="${c.name}" />` : '';
        const cTitle = `${type === 'weak' ? 'Débil contra' : 'Fuerte contra'} · ${c.name}`.replace(/"/g, '&quot;');
        const cBody = (type === 'weak'
          ? (c.in_draft ? `${c.name} está en el equipo enemigo: juega con respeto y adapta runas/hechizos.` : `Matchup desfavorable para tu campeón en fase de líneas o teamfights.`)
          : (c.in_draft ? `${c.name} está en el equipo enemigo: matchup favorable para buscar prioridad.` : `Matchup favorable para tu campeón en este rol.`)).replace(/"/g, '&quot;');
        return `<div class="counter-item ${hitCls}" data-tip-title="${cTitle}" data-tip="${cBody}">
          ${ava}
          <div class="counter-name">${c.name}</div>
          ${badge}
        </div>`;
      }).join('');
      return `<div class="counter-group ${type}">
        <div class="counter-group-title">${label}</div>
        <div class="counter-row">${itemsHtml}</div>
      </div>`;
    };
    const leftList = ct.left || ct.weak || [];
    const rightList = ct.right || ct.strong || [];
    const leftType = ct.left_type || 'weak';
    const rightType = ct.right_type || 'strong';
    const cleanLbl = (raw, type) => {
      if (!raw) return type === 'weak' ? '▼ Débil contra' : '▲ Fuerte contra';
      return String(raw)
        .replace(/^🔻\s*/, '▼ ')
        .replace(/^🔺\s*/, '▲ ')
        .replace(/\s*\([^)]*\)\s*$/, '');
    };
    const leftLbl = cleanLbl(ct.left_label, leftType);
    const rightLbl = cleanLbl(ct.right_label, rightType);
    ctBody.innerHTML = `${renderCol(leftList, leftType, leftLbl)}${renderCol(rightList, rightType, rightLbl)}`;
  } else if (ctCard) {
    ctCard.classList.add('hidden');
  }
}

function renderItemSlot(elId, itemObj, fallbackText, currentGold = 0, extraActionHtml = '') {
  const el = document.getElementById(elId);
  if (!el) return;
  const row = el.closest('.build-row');
  if (row) {
    row.classList.remove('row-bought', 'row-next');
  }
  if (!itemObj || !itemObj.name) {
    el.textContent = fallbackText || '--';
    return;
  }
  const iconHtml = itemObj.icon
    ? `<img class="item-icon" src="${itemObj.icon}" alt="${itemObj.name}" data-item-id="${itemObj.id || ''}" loading="lazy" />`
    : '';
  const tagHtml = itemObj.tag ? ` <span class="item-tag">(${itemObj.tag})</span>` : '';
  const st = itemObj.status || 'pending';
  const stLabel = itemObj.status_label || '⏳ Pendiente';
  const stClass = st === 'bought' ? 'status-bought' : (st === 'next' ? 'status-next' : 'status-pending');
  if (row) {
    row.classList.remove('row-bought', 'row-next', 'row-pending');
    if (st === 'bought') row.classList.add('row-bought');
    else if (st === 'next') row.classList.add('row-next');
    else row.classList.add('row-pending');
  }
  let recipeHtml = '';
  let inlineNextCompHtml = '';
  const rec = itemObj.recipe;
  const bp = itemObj.buy_plan;
  if (st === 'next' && bp) {
    if (bp.can_complete_full) {
      recipeHtml = `<div class="sub-prio-row is-next">
        <span class="gold-ready-pill">💰 Oro listo para completar (${bp.remaining_total}g)</span>
      </div>`;
    } else {
      const aff = Array.isArray(bp.affordable_now) ? bp.affordable_now : [];
      const chips = aff.map(c => {
        const ico = c.icon ? `<img class="sub-comp-ico" src="${c.icon}" alt="${c.name}" data-item-id="${c.id || ''}" />` : '';
        return `<span class="sub-comp-chip">${ico}<span class="sub-comp-name">${c.name}</span><span class="sub-comp-gold">${c.gold}g</span></span>`;
      }).join('');
      const buyNowPart = chips
        ? `<span class="sub-prio-lbl">🛍️ Según tu oro:</span>${chips}`
        : (rec && Array.isArray(rec.components) && rec.components.find(c => !c.owned)
          ? (() => {
            const nc = rec.components.find(c => !c.owned);
            const ico = nc.icon ? `<img class="sub-comp-ico" src="${nc.icon}" alt="${nc.name}" data-item-id="${nc.id || ''}" />` : '';
            return `<span class="sub-prio-lbl">1º comprar:</span><span class="sub-comp-chip">${ico}<span class="sub-comp-name">${nc.name}</span><span class="sub-comp-gold">${nc.gold}g</span></span>`;
          })()
          : '');
      const missTxt = bp.missing_gold > 0
        ? `<span class="missing-gold-tag" data-tip-title="Oro para completar · ${itemObj.name}" data-tip="Oro restante para completar el ítem entero (${itemObj.name}), independiente del precio del componente parcial.">Faltan ${bp.missing_gold}g para completar</span>`
        : '';
      recipeHtml = `<div class="sub-prio-row is-next buy-now-row">${buyNowPart}${missTxt}</div>`;
    }
  } else if (rec && Array.isArray(rec.components) && rec.components.length > 0 && st === 'pending') {
    // Ítems futuros (3º–6º): componente 1º inline en 1 sola línea horizontal (siempre visible)
    const nextComp = rec.components.find(c => !c.owned) || rec.components[0];
    if (nextComp) {
      const ico = nextComp.icon ? `<img class="sub-comp-ico-xs" src="${nextComp.icon}" alt="${nextComp.name}" data-item-id="${nextComp.id || ''}" />` : '';
      inlineNextCompHtml = `<span class="sub-comp-inline" data-item-id="${nextComp.id || ''}" data-tip-title="1º componente: ${nextComp.name}" data-tip="Componente inicial recomendado (${nextComp.gold}g) para armar ${itemObj.name}."><span class="muted">1º:</span>${ico}<span class="sub-comp-gold">${nextComp.gold}g</span></span>`;
    }
  } else if (rec && Array.isArray(rec.components) && rec.components.length > 0 && st === 'next') {
    const ownedCount = rec.components.filter(c => c.owned).length;
    const totalComps = rec.components.length;
    const nextComp = rec.components.find(c => !c.owned);
    if (nextComp) {
      const ico = nextComp.icon ? `<img class="sub-comp-ico" src="${nextComp.icon}" alt="${nextComp.name}" data-item-id="${nextComp.id || ''}" />` : '';
      const prog = ownedCount > 0 ? `<span class="sub-comp-ok">✓ ${ownedCount}/${totalComps}</span>` : '';
      const goldNow = Number(currentGold) || 0;
      const goldReadyBadge = (rec.total_gold > 0 && goldNow >= rec.total_gold)
        ? '<span class="gold-ready-pill">💰 Oro listo (ítem)</span>'
        : ((nextComp.gold > 0 && goldNow >= nextComp.gold)
          ? '<span class="gold-ready-pill">💰 Oro listo</span>'
          : '');
      recipeHtml = `<div class="sub-prio-row is-next">
        <span class="sub-prio-lbl">${ownedCount > 0 ? 'Siguiente:' : '1º comprar:'}</span>
        <span class="sub-comp-chip">${ico}<span class="sub-comp-name">${nextComp.name}</span><span class="sub-comp-gold">${nextComp.gold}g</span></span>
        ${prog}${goldReadyBadge}
      </div>`;
    } else if (rec.combine_gold > 0) {
      const goldNow = Number(currentGold) || 0;
      const combReady = (goldNow >= rec.combine_gold)
        ? '<span class="gold-ready-pill">💰 Oro listo</span>'
        : '';
      recipeHtml = `<div class="sub-prio-row is-next">
        <span class="sub-prio-lbl">Completar:</span>
        <span class="sub-comp-chip owned"><span class="sub-comp-ok">✓ Componentes listos</span><span class="sub-comp-gold">+ ${rec.combine_gold}g</span></span>
        ${combReady}
      </div>`;
    }
  }
  const compactStatusLabel = st === 'pending' ? '⏳' : stLabel;
  const statusTip = st === 'pending' ? ' data-tip="Ítem pendiente en tu orden de compra"' : '';
  let goldProgHtml = '';
  if (st === 'next') {
    const goldNow = Math.max(0, Number(currentGold) || 0);
    const totalGold = Number(rec && rec.total_gold) || Number(itemObj.gold) || Number(bp && bp.total_gold) || 0;
    let pct = null;
    if (bp && bp.can_complete_full) {
      pct = 100;
    } else if (totalGold > 0) {
      let ownedGold = 0;
      if (bp && Number(bp.remaining_total) > 0 && Number(bp.remaining_total) <= totalGold) {
        ownedGold = totalGold - Number(bp.remaining_total);
      } else if (rec && Array.isArray(rec.components)) {
        ownedGold = rec.components.reduce((acc, c) => acc + (c && c.owned ? (Number(c.gold) || 0) : 0), 0);
      }
      pct = Math.max(0, Math.min(100, Math.round(((ownedGold + goldNow) / totalGold) * 100)));
    }
    if (pct !== null) {
      const tipProg = totalGold > 0
        ? `Oro actual en bolsillo + componentes ya comprados respecto al costo total de ${itemObj.name} (${totalGold}g).`
        : `Progreso de oro acumulado hacia ${itemObj.name}.`;
      goldProgHtml = `<div class="next-gold-prog" data-tip-title="Progreso hacia ${String(itemObj.name || 'ítem').replace(/"/g, '&quot;')} (${pct}%)" data-tip="${tipProg.replace(/"/g, '&quot;')}"><div class="next-gold-track"><div class="next-gold-fill" style="width:${pct}%"></div></div><span class="next-gold-pct">${pct}%</span></div>`;
    }
  }
  el.innerHTML = `<div class="build-item-main">${iconHtml}<span class="build-item-title">${itemObj.name}${tagHtml}</span>${inlineNextCompHtml}${extraActionHtml}<span class="item-status ${stClass}"${statusTip}>${compactStatusLabel}</span></div>${recipeHtml}${goldProgHtml}`;
}

function toggleLivePerformance() {
  const dr = document.getElementById('live-perf-drawer');
  const btn = document.getElementById('btn-toggle-live-perf');
  if (!dr || !btn) return;
  const open = dr.classList.toggle('hidden') === false;
  btn.setAttribute('aria-expanded', open ? 'true' : 'false');
  btn.textContent = open ? '▴ Rendimiento (5)' : '▾ Rendimiento (5)';
}

function toggleBuildReasons() {
  const bx = document.getElementById('live-build-reasons-block');
  const btn = document.getElementById('btn-toggle-build-reasons');
  if (!bx || !btn) return;
  const open = bx.classList.toggle('hidden') === false;
  btn.setAttribute('aria-expanded', open ? 'true' : 'false');
  btn.textContent = open ? '▴ Por qué esta build' : '▾ Por qué esta build';
}

function renderLiveChecklist(checklist) {
  const bar = document.getElementById('live-checklist-bar');
  if (!bar) return;
  if (!checklist || !Array.isArray(checklist.items)) {
    bar.innerHTML = '';
    return;
  }
  const pills = checklist.items.map(it => {
    const st = it.status || (it.ok ? 'ok' : 'bad');
    const icon = st === 'ok' ? '✅' : (st === 'warn' ? '⚠️' : (st === 'neutral' ? '⏳' : '❌'));
    return `
      <span class="live-chk-pill ${st}">
        ${icon} ${it.label}: <strong>${it.detail}</strong>
      </span>
    `;
  }).join('');
  bar.innerHTML = `${pills}<span class="live-chk-summary">${checklist.summary}</span>`;
}

function renderLiveGame(data) {
  const live = data.live_game;
  const build = data.live_build;
  if (!live || !build) return;

  const me = live.me;
  const myGoldNow = Number(me.gold) || 0;
  document.getElementById('live-champ-time').textContent = `${me.champion} (${formatRoleLabel(me.role)}) · ${live.game_time_str}`;
  const myChampIcoEl = document.getElementById('live-my-champ-ico');
  if (myChampIcoEl) {
    const meAllyObj = Array.isArray(live.allies) ? live.allies.find(a => a && a.is_me) : null;
    const myIcoUrl = me.champion_icon || (meAllyObj && meAllyObj.champion_icon) || (build && build.champ_icon) || '';
    if (myIcoUrl) {
      myChampIcoEl.src = myIcoUrl;
      myChampIcoEl.alt = me.champion || '';
      myChampIcoEl.onerror = () => { myChampIcoEl.classList.add('hidden'); };
      myChampIcoEl.classList.remove('hidden');
    } else {
      myChampIcoEl.classList.add('hidden');
    }
  }

  // Franja de Lectura en 2 segundos (Siguiente compra + Amenaza #1 + Misión activa)
  const glanceEl = document.getElementById('live-glance-bar');
  if (glanceEl) {
    const allSlots = [
      build.boots_item,
      ...(build.core_items || []),
      ...(build.situational_items || []),
      build.quest_item_6,
    ].filter(Boolean);
    const nextSlot = allSlots.find(s => s.status === 'next') || allSlots.find(s => s.status !== 'bought');
    let buyHtml = `<div class="glance-cell buy"><div class="glance-body"><div class="glance-lbl">🛒 Siguiente compra</div><div class="glance-main">Build completa</div></div></div>`;
    if (build.full_build_advice && build.full_build_advice.elixir) {
      const elx = build.full_build_advice.elixir;
      const eIco = elx.icon ? `<img class="glance-ico" src="${elx.icon}" alt="${elx.name}" />` : '';
      const goldElx = myGoldNow >= 500 ? '<span class="gold-ready-pill">💰 500g listo</span>' : '';
      buyHtml = `<div class="glance-cell buy">${eIco}<div class="glance-body"><div class="glance-lbl">🧪 Build Completa · Elixir</div><div class="glance-main">${elx.name} ${goldElx}</div><div class="glance-sub">Revisa abajo los swaps opcionales de Late Game</div></div></div>`;
    } else if (nextSlot) {
      const nIco = nextSlot.icon ? `<img class="glance-ico" src="${nextSlot.icon}" alt="${nextSlot.name}" />` : '';
      const bp = nextSlot.buy_plan;
      const rec = nextSlot.recipe;
      if (bp) {
        const goldPill = bp.can_complete_full
          ? '<span class="gold-ready-pill">💰 Oro listo (ítem)</span>'
          : (bp.affordable_now && bp.affordable_now.length
            ? '<span class="gold-ready-pill">🛍️ Componentes disponibles</span>'
            : '');
        let subCompTxt = '';
        if (bp.can_complete_full) {
          subCompTxt = `Completa el ítem ahora (${bp.remaining_total}g)`;
        } else if (bp.affordable_now && bp.affordable_now.length) {
          const names = bp.affordable_now.map(c => `<strong>${c.name}</strong> (${c.gold}g)`).join(' + ');
          subCompTxt = `${names} · Faltan ${bp.missing_gold}g para completar`;
        } else {
          const nextComp = rec && Array.isArray(rec.components) ? rec.components.find(c => !c.owned) : null;
          subCompTxt = nextComp
            ? `1º: <strong>${nextComp.name}</strong> (${nextComp.gold}g) · Faltan ${bp.missing_gold}g para completar`
            : `Faltan ${bp.missing_gold}g para completar`;
        }
        buyHtml = `<div class="glance-cell buy">${nIco}<div class="glance-body"><div class="glance-lbl">🛒 Siguiente compra</div><div class="glance-main">${nextSlot.name} ${goldPill}</div><div class="glance-sub">${subCompTxt}</div></div></div>`;
      } else {
        const nextComp = rec && Array.isArray(rec.components) ? rec.components.find(c => !c.owned) : null;
        const readyFull = rec && rec.total_gold > 0 && myGoldNow >= rec.total_gold;
        const readyComp = nextComp && nextComp.gold > 0 && myGoldNow >= nextComp.gold;
        const goldPill = readyFull
          ? '<span class="gold-ready-pill">💰 Oro listo (ítem)</span>'
          : (readyComp ? '<span class="gold-ready-pill">💰 Oro listo</span>' : '');
        const subCompTxt = nextComp
          ? `1º: <strong>${nextComp.name}</strong> (${nextComp.gold}g)`
          : (rec && rec.combine_gold > 0 ? `Combinar: +${rec.combine_gold}g` : '');
        buyHtml = `<div class="glance-cell buy">${nIco}<div class="glance-body"><div class="glance-lbl">🛒 Siguiente compra</div><div class="glance-main">${nextSlot.name} ${goldPill}</div><div class="glance-sub">${subCompTxt}</div></div></div>`;
      }
    }

    const sortedEn = [...(live.enemies || [])].sort((a, b) => (b.threat_score || 0) - (a.threat_score || 0));
    const topEn = sortedEn[0];
    let threatHtml = `<div class="glance-cell threat"><div class="glance-body"><div class="glance-lbl">🔥 Amenaza #1</div><div class="glance-main">Sin amenaza destacada</div></div></div>`;
    if (topEn) {
      const eIco = topEn.champion_icon ? `<img class="glance-ico round" src="${topEn.champion_icon}" alt="${topEn.champion}" />` : '';
      const dmgT = topEn.damage_type || 'AD';
      const dmgCls = dmgT === 'AP' ? 'dmg-ap' : 'dmg-ad';
      const scRank = topEn.scout && topEn.scout.rank ? ` · ${topEn.scout.rank}` : '';
      threatHtml = `<div class="glance-cell threat">${eIco}<div class="glance-body"><div class="glance-lbl">🔥 Amenaza #1 rival</div><div class="glance-main">${topEn.champion} <span class="dmg-tag ${dmgCls}">${dmgT}</span></div><div class="glance-sub"><strong>${topEn.kills}/${topEn.deaths}/${topEn.assists}</strong> · ${topEn.cs} CS${scRank}</div></div></div>`;
    }

    const mc = data.micro_challenge;
    const mTitle = mc ? (mc.title || 'Misión activa') : 'Disciplina de partida';
    const mDetail = mc ? (mc.detail || '') : `Llevas ${me.deaths} muertes · ${me.cs_per_min} CS/m`;
    const mBadge = mc ? `<span class="pill ${mc.status === 'ok' ? 'pill-green' : (mc.status === 'bad' ? 'pill-danger' : 'pill-gold')}" style="font-size:0.7rem;padding:2px 7px;">${mc.badge || '--'}</span>` : '';
    const missionHtml = `<div class="glance-cell mission"><div class="glance-body"><div class="glance-lbl">🎯 Misión activa</div><div class="glance-main">${mTitle} ${mBadge}</div><div class="glance-sub">${mDetail}</div></div></div>`;

    glanceEl.innerHTML = `${buyHtml}${threatHtml}${missionHtml}`;
  }

  const isAramLive = String(live.game_mode || '').toUpperCase() === 'ARAM'
    || String(live.game_mode || '').toUpperCase() === 'KIWI'
    || String(live.queue_label || '').toUpperCase().includes('ARAM');

  const kdaEl = document.getElementById('live-kda');
  kdaEl.textContent = `${me.kills} / ${me.deaths} / ${me.assists}`;
  kdaEl.className = (me.deaths >= (isAramLive ? 9 : 4) ? 'text-bad' : 'text-good');

  const csLbl = document.getElementById('live-cs-lbl');
  const isSupLive = String(me.role || '').toLowerCase() === 'support' || String(me.role || '').toLowerCase() === 'soporte';
  if (csLbl) csLbl.textContent = isAramLive ? 'CS/m (ARAM)' : (isSupLive ? 'CS/m (Soporte)' : 'CS/m');
  const gameSecLive = Number(live.game_time_sec || 0);
  const earlyNeutralLive = gameSecLive < 120;
  const teamKillsLive = (live.allies || []).reduce((acc, a) => acc + (Number(a.kills) || 0), 0);
  const kpNeutralLive = earlyNeutralLive || teamKillsLive === 0;
  const liveRoleL = String(me.role || 'ADC').toLowerCase();
  const roleKpTarget = isAramLive ? 60 : (liveRoleL === 'support' || liveRoleL === 'soporte' ? 58 : (liveRoleL === 'jungla' || liveRoleL === 'jungle' ? 56 : (liveRoleL === 'top' ? 44 : 50)));
  const csEl = document.getElementById('live-cs');
  csEl.textContent = isSupLive ? 'N/A' : `${me.cs_per_min} (${me.cs})`;
  csEl.className = (isSupLive || isAramLive || earlyNeutralLive) ? 'muted' : (me.role === 'ADC' ? (me.cs_per_min >= 6.8 ? 'text-good' : 'text-bad') : '');

  const kpLbl = document.getElementById('live-kp-lbl');
  if (kpLbl) kpLbl.textContent = 'KP%';
  const kpEl = document.getElementById('live-kp');
  kpEl.textContent = `${me.kp_pct}%`;
  kpEl.className = kpNeutralLive ? 'muted' : (me.kp_pct >= roleKpTarget ? 'text-good' : 'text-bad');

  document.getElementById('live-vision-gold').textContent = isAramLive ? `${me.gold}g` : `${me.ward_score} vis · ${me.gold}g`;
  renderLiveChecklist(data.live_checklist);

  // Fila 1 Hero 🎯 Misión Prioritaria (Coach First)
  const mTitleEl = document.getElementById('live-mission-title');
  const mStepEl = document.getElementById('live-mission-step');
  const mDotsEl = document.getElementById('live-mission-dots');
  const mFillEl = document.getElementById('live-mission-bar-fill');
  const mLiveEl = document.getElementById('live-mission-live-status');
  const mcObj = data.micro_challenge || {};
  const lmObj = data.live_mission || null;
  const tmObj = lmObj || ((data.block && data.block.training_mission) ? data.block.training_mission : null);
  const tmAct = (tmObj && tmObj.active) ? tmObj.active : null;
  const isMissionPaused = Boolean(
    (lmObj && lmObj.paused)
    || (mcObj && (mcObj.paused || /misi[oó]n pausada|fuera del rol de tu misi[oó]n/i.test(String(mcObj.title || '') + ' ' + String(mcObj.detail || ''))))
  );
  if (mTitleEl && mStepEl && mDotsEl && mFillEl && mLiveEl) {
    if (isAramLive) {
      mStepEl.textContent = '❄️ ARAM';
      mTitleEl.textContent = '❄️ Mantener ≥ 60% KP en ARAM';
      mDotsEl.innerHTML = '';
      mFillEl.style.width = `${Math.min(100, Math.round((Number(me.kp_pct || 0) / 60) * 100))}%`;
      mLiveEl.textContent = `Llevas ${me.kp_pct}% KP`;
      mLiveEl.removeAttribute('data-tip');
    } else if (isMissionPaused) {
      const prog = tmAct ? Number(tmAct.progress || 0) : 0;
      const tg = tmAct ? Number(tmAct.target_games || 5) : 5;
      mStepEl.textContent = tmAct ? `${prog}/${tg}` : 'Pausada';
      mTitleEl.textContent = tmAct ? tmAct.title : 'Misión pausada · rol/cola diferente';
      mDotsEl.innerHTML = Array.from({ length: tg }, (_, i) => `<span class="lh-dot ${i < prog ? 'done' : ''}"></span>`).join('');
      mFillEl.style.width = `${Math.round((prog / Math.max(1, tg)) * 100)}%`;
      mLiveEl.textContent = (lmObj && lmObj.pause_label) || 'Misión pausada · rol/cola diferente';
      const pDet = (lmObj && lmObj.pause_detail) || mcObj.detail || 'El rol o la cola de esta partida difiere de tu Misión Prioritaria. Tu progreso original se mantiene intacto.';
      mLiveEl.setAttribute('data-tip', pDet);
    } else if (tmAct) {
      const prog = Number(tmAct.progress || 0);
      const tg = Number(tmAct.target_games || 5);
      mStepEl.textContent = `${prog}/${tg}`;
      mTitleEl.textContent = tmAct.title || mcObj.title || 'Misión Prioritaria';
      mDotsEl.innerHTML = Array.from({ length: tg }, (_, i) => `<span class="lh-dot ${i < prog ? 'done' : ''}"></span>`).join('');
      mFillEl.style.width = `${Math.round((prog / Math.max(1, tg)) * 100)}%`;
      mLiveEl.removeAttribute('data-tip');
      const mk = tmAct.metric_key;
      if (mk === 'pinks') {
        mLiveEl.textContent = 'Se confirma al terminar vía Match-V5';
      } else if (mk === 'deaths') {
        mLiveEl.textContent = `Llevas ${me.deaths} muertes`;
      } else if (mk === 'cs_min') {
        mLiveEl.textContent = `Llevas ${me.cs_per_min} CS/m`;
      } else if (mk === 'kp') {
        mLiveEl.textContent = `Llevas ${me.kp_pct}% KP`;
      } else if (mk === 'vspm') {
        mLiveEl.textContent = `Llevas ${me.ward_score} de visión`;
      } else {
        mLiveEl.textContent = mcObj.detail || `Llevas ${me.deaths} muertes`;
      }
    } else {
      mStepEl.textContent = mcObj.badge || 'En curso';
      mTitleEl.textContent = mcObj.title || 'Disciplina de partida';
      mDotsEl.innerHTML = '';
      mFillEl.style.width = '20%';
      mLiveEl.textContent = mcObj.detail || `Llevas ${me.deaths} muertes`;
    }
  }

  const stylePill = document.getElementById('build-style-pill');
  if (stylePill) {
    stylePill.textContent = build.build_style || 'Auto-actualizable';
  }

  const liveQuest = document.getElementById('live-role-quest');
  if (liveQuest && build.role_quest) {
    liveQuest.classList.remove('hidden');
    liveQuest.innerHTML = `<strong>${build.role_quest.badge}:</strong> ${build.role_quest.reward}`;
  } else if (liveQuest) {
    liveQuest.classList.add('hidden');
  }

  const earlyBar = document.getElementById('live-early-pathing');
  if (earlyBar) {
    const ep = build.early_pathing;
    if (ep && (ep.starter || ep.first_back)) {
      const parts = [];
      if (ep.starter) {
        const sIco = ep.starter.icon ? `<img class="ep-ico" src="${ep.starter.icon}" alt="${ep.starter.name}" />` : '';
        parts.push(`<span class="ep-seg" data-tip-title="Ítem Inicial" data-tip="${String(ep.starter.reason || '').replace(/"/g, '&quot;')}"><span class="ep-lbl">Inicial:</span> ${sIco}<strong>${ep.starter.name}</strong> <span class="muted">(${ep.starter.gold}g)</span></span>`);
      }
      if (ep.first_back) {
        const fIco = ep.first_back.icon ? `<img class="ep-ico" src="${ep.first_back.icon}" alt="${ep.first_back.name}" />` : '';
        const altPart = ep.first_back.alt ? ` <span class="muted">· alt: ${ep.first_back.alt}</span>` : '';
        const fbTarget = ep.first_back.core_item_name ? `Componente principal de ${ep.first_back.core_item_name} (receta oficial Data Dragon).` : 'Componente principal de tu 1º Núcleo (receta oficial Data Dragon).';
        parts.push(`<span class="ep-seg" data-tip-title="Objetivo de 1er Back" data-tip="${fbTarget.replace(/"/g, '&quot;')}"><span class="ep-lbl">🎯 1er Back:</span> ${fIco}<strong>${ep.first_back.name}</strong> <span class="ep-gold">(${ep.first_back.gold}g)</span>${altPart}</span>`);
      }
      earlyBar.innerHTML = parts.join('<span class="ep-sep">|</span>');
      earlyBar.classList.remove('hidden');
    } else {
      earlyBar.classList.add('hidden');
      earlyBar.innerHTML = '';
    }
  }

  const liveBootsHint = document.getElementById('live-boots-hint');
  if (liveBootsHint) {
    if (build.boots_hint) {
      liveBootsHint.innerHTML = `<span>${build.boots_hint}</span>`;
      liveBootsHint.classList.remove('hidden');
    } else {
      liveBootsHint.classList.add('hidden');
      liveBootsHint.innerHTML = '';
    }
  }

  // Franja ultra-compacta de 1 sola línea (~26px): Orden de Habilidades (Lvl 1–10) en vivo
  const liveSkillEl = document.getElementById('live-skill-order-strip');
  if (liveSkillEl) {
    const sk = build.skill_order;
    if (sk && sk.max) {
      const maxParts = String(sk.max).split('>').map(s => s.trim().toUpperCase()).filter(Boolean);
      const firstMax = maxParts[0] || 'Q';
      const secondMax = maxParts[1] || (firstMax === 'Q' ? 'W' : 'Q');
      const thirdMax = maxParts[2] || (['Q', 'W', 'E'].find(k => k !== firstMax && k !== secondMax) || 'E');
      const l13 = Array.isArray(sk.lvl13) && sk.lvl13.length >= 3
        ? sk.lvl13.slice(0, 3).map(x => String(x).trim().toUpperCase())
        : [firstMax, secondMax, thirdMax];
      const seq10 = [l13[0], l13[1], l13[2], firstMax, firstMax, 'R', firstMax, secondMax, firstMax, secondMax];
      const seqStr = seq10.map((k, idx) =>
        k === 'R' ? `<span class="sk-r-pill">${idx + 1}:R</span>` : `${idx + 1}:${k}`
      ).join(' · ');
      liveSkillEl.innerHTML = `<strong>Habilidades (${sk.max}):</strong> <span class="sk-seq">${seqStr}</span>`;
      liveSkillEl.setAttribute('data-tip-title', `Orden de Habilidades (${sk.max})`);
      liveSkillEl.setAttribute('data-tip', `Secuencia recomendada de niveles 1 a 10 para priorizar ${sk.max} (subiendo R siempre en niveles 6, 11 y 16).`);
      liveSkillEl.classList.remove('hidden');
    } else {
      liveSkillEl.classList.add('hidden');
      liveSkillEl.innerHTML = '';
    }
  }

  const liveSupEvo = document.getElementById('live-support-evo');
  if (liveSupEvo) {
    if (build.support_evolution) {
      liveSupEvo.classList.remove('hidden');
      liveSupEvo.innerHTML = renderSupportEvoHtml(build.support_evolution);
    } else {
      liveSupEvo.classList.add('hidden');
      liveSupEvo.innerHTML = '';
    }
  }

  const fbBox = document.getElementById('live-full-build-box');
  if (fbBox) {
    const fba = build.full_build_advice;
    const hasElixir = Boolean(fba && fba.elixir);
    const hasSwaps = Boolean(fba && Array.isArray(fba.swaps) && fba.swaps.length > 0);
    if (hasElixir || hasSwaps) {
      const elxHtml = hasElixir
        ? (() => {
          const elx = fba.elixir;
          const elxIco = elx.icon ? `<img class="sup-evo-ico" src="${elx.icon}" alt="${elx.name}" />` : '';
          return `<div class="fb-elixir-row">${elxIco}<div><strong>${elx.name} (${elx.gold}g)</strong><div class="muted" style="font-size:0.75rem;">${elx.reason}</div></div></div>`;
        })()
        : '';
      const swapsHtml = (fba.swaps || []).map(sw => {
        const oIco = sw.old_icon ? `<img class="sub-comp-ico" src="${sw.old_icon}" alt="${sw.old_name}" />` : '';
        const nIco = sw.new_icon ? `<img class="sub-comp-ico" src="${sw.new_icon}" alt="${sw.new_name}" />` : '';
        const rsnHtml = sw.reason ? `<div class="fb-swap-reason">${sw.reason}</div>` : '';
        return `<div class="fb-swap-row">
          <div class="fb-swap-top">
            <span class="fb-swap-tag">${sw.label}</span>
            <span class="fb-swap-items">${oIco}${sw.old_name} → ${nIco}<strong>${sw.new_name}</strong></span>
            <span class="fb-swap-cost">~${sw.net_gold}g netos</span>
          </div>
          ${rsnHtml}
        </div>`;
      }).join('');
      const hdrText = hasElixir ? '🧪 Modo Build Completa · Late Game' : '🔄 Ajuste inteligente · Late Game';
      fbBox.classList.remove('hidden');
      fbBox.innerHTML = `
        <div class="fb-hdr">${hdrText}</div>
        ${elxHtml}
        ${swapsHtml ? `<div class="fb-swaps-list">${swapsHtml}</div>` : ''}
      `;
    } else {
      fbBox.classList.add('hidden');
      fbBox.innerHTML = '';
    }
  }

  const dmgBar = document.getElementById('enemy-dmg-profile-bar');
  if (dmgBar) {
    const dp = build.threats && build.threats.damage_profile;
    if (dp) {
      dmgBar.classList.remove('hidden');
      dmgBar.setAttribute('data-tip-title', 'Balance de daño rival');
      dmgBar.setAttribute('data-tip', `Distribución estimada del daño enemigo (${dp.ap_pct}% Mágico / ${dp.ad_pct}% Físico) usada para adaptar tus botas y resistencias.`);
      const resNote = build.threats.resistance_note_active || '';
      dmgBar.innerHTML = `
        <div class="dmg-prof-top">
          <span class="dmg-ap-lbl">✨ ${dp.ap_pct}% Mágico</span>
          <span class="muted" style="font-size:0.7rem;">Balance de daño rival</span>
          <span class="dmg-ad-lbl">⚔️ ${dp.ad_pct}% Físico</span>
        </div>
        <div class="dmg-prof-track">
          <div class="dmg-prof-ap" style="width:${dp.ap_pct}%;"></div>
          <div class="dmg-prof-ad" style="width:${dp.ad_pct}%;"></div>
        </div>
        ${resNote ? `<div class="passive-res-note" style="margin-top:6px;">🛡️ ${resNote}</div>` : ''}
      `;
    } else {
      dmgBar.classList.add('hidden');
      dmgBar.innerHTML = '';
    }
  }

  const myGold = Number(me.gold) || 0;
  const bootsMissionBtnHtml = build.show_boots_mission_btn
    ? `<button type="button" class="btn-boots-mission" onclick="markBootsInMissionSlot()" data-tip-title="Misión Bot 2026" data-tip="Si ya completaste Misión Bot y Riot movió tus botas al slot dedicado (slot 8), márcalo aquí para avanzar al siguiente ítem.">✓ Ya en slot de misión</button>`
    : '';
  renderItemSlot('build-boots', build.boots_item, build.boots, myGold, bootsMissionBtnHtml);
  renderItemSlot('build-core-1', (build.core_items || [])[0], build.core[0], myGold);
  renderItemSlot('build-core-2', (build.core_items || [])[1], build.core[1], myGold);
  renderItemSlot('build-sit-1', (build.situational_items || [])[0], build.situational[0], myGold);
  renderItemSlot('build-sit-2', (build.situational_items || [])[1], build.situational[1], myGold);
  const row5 = document.getElementById('build-row-5');
  if (row5 && (build.situational_items || [])[2]) {
    row5.classList.remove('hidden');
    renderItemSlot('build-sit-3', (build.situational_items || [])[2], build.situational[2], myGold);
  } else if (row5) {
    row5.classList.add('hidden');
  }
  const row6 = document.getElementById('build-row-6');
  if (row6 && build.quest_item_6) {
    row6.classList.remove('hidden');
    renderItemSlot('build-sit-4', build.quest_item_6, build.quest_item_6.display, myGold);
  } else if (row6) {
    row6.classList.add('hidden');
  }
  setList('build-reasons', build.reasons);

  const gBox = document.getElementById('live-gemini-box');
  if (gBox) {
    gBox.classList.add('hidden');
  }

  const fedBadge = document.getElementById('live-fed-badge');
  if (build.threats && build.threats.fed_enemies && build.threats.fed_enemies.length > 0) {
    fedBadge.classList.remove('hidden');
    fedBadge.textContent = `Más feedeado: ${build.threats.fed_enemies[0]}`;
  } else {
    fedBadge.classList.add('hidden');
  }

  const mostFedChamp = build.threats ? build.threats.most_fed_champ : null;

  // Tabla compacta de enemigos ordenada por amenaza (threat_score) con caché anti-parpadeo
  const wrap = document.getElementById('live-enemies-table');
  const sortedEnemies = [...(live.enemies || [])].sort(
    (a, b) => (b.threat_score || 0) - (a.threat_score || 0)
  );
  const enemySig = JSON.stringify({ mostFedChamp, enemies: sortedEnemies });
  if (enemySig !== window._lastEnemyTableSig) {
    window._lastEnemyTableSig = enemySig;
    const rows = sortedEnemies.map(e => {
    const TRINKET_IDS = new Set(['3340', '3363', '3364', '3330', '3513']);
    const iconItems = (Array.isArray(e.item_icons) ? e.item_icons : []).filter(
      it => it && it.icon && Number(it.id) > 0 && !TRINKET_IDS.has(String(it.id)) && !String(it.icon).endsWith('/0.png')
    );
    const itemsSrc = ((e.items_es_mx && e.items_es_mx.length) ? e.items_es_mx : (e.items || [])).filter(
      it => it && String(it).trim() !== '0'
    );
    let itemsCellHtml = '<span class="muted">Sin ítems</span>';
    if (iconItems.length > 0) {
      itemsCellHtml = `<div class="enemy-items-icons">${iconItems.map(it => `<img class="enemy-item-icon" src="${it.icon}" alt="${it.name}" data-item-id="${it.id || ''}" loading="lazy" onerror="this.style.display='none'" />`).join('')}</div>`;
    } else if (itemsSrc.length > 0) {
      itemsCellHtml = `<span class="muted">${itemsSrc.slice(0, 3).join(', ')}</span>`;
    }
    const isTopFed = mostFedChamp && e.champion === mostFedChamp;
    const isFed = (e.kills >= 4 && (e.kills - e.deaths) >= 2) || e.kills >= 6;
    const dmg = e.damage_type || 'AD';
    const dmgClass = dmg === 'AP' ? 'dmg-ap' : 'dmg-ad';
    const cIcon = e.champion_icon ? `<img class="champ-icon-xs" src="${e.champion_icon}" alt="${e.champion}" />` : '';
    let scoutRowHtml = '';
    let hoverTipAttr = '';
    if (e.is_bot) {
      scoutRowHtml = `<div class="scout-row"><span class="scout-bot">🤖 Bot</span></div>`;
    } else if (e.is_streamer_mode) {
      scoutRowHtml = `<div class="scout-row"><span class="scout-streamer" data-tip-title="Modo Streamer" data-tip="Jugador con privacidad activa (respetamos su privacidad, 0 consultas a Riot API).">🔒 Modo Streamer</span></div>`;
    } else if (e.scout && e.scout.rank) {
      // Rango y 👥 Dúo/Premade visibles directo; WR%, partidas y etiquetas Peligro/Punto débil en #ef-tooltip (cero ruido/tilt)
      const wrTxt = (e.scout.wr !== null && e.scout.wr !== undefined) ? `${e.scout.wr}% WR (${e.scout.games}p)` : 'Sin WR';
      const tagTxt = e.scout.tag ? ` · ${e.scout.tag}` : '';
      const tipTitle = `${e.champion} · ${e.scout.rank}`;
      const tipBody = `${wrTxt}${tagTxt}. K/D/A actual: ${e.kills}/${e.deaths}/${e.assists} (${e.cs} CS).`.replace(/"/g, '&quot;');
      hoverTipAttr = ` data-tip-title="${tipTitle.replace(/"/g, '&quot;')}" data-tip="${tipBody}" style="cursor:help;"`;
      const rankPart = `<span class="scout-rank ${e.scout.tier || ''}">${e.scout.rank}</span>`;
      let premadePart = '';
      if (e.scout.premade_group) {
        const pg = Number(e.scout.premade_group) === 2 ? 2 : 1;
        const pSize = Number(e.scout.premade_size || 2);
        const pShared = Number(e.scout.premade_shared || 2);
        const pLbl = pSize >= 3 ? `Premade (${pSize})` : 'Dúo';
        premadePart = `<span class="premade-pill pm-g${pg}" data-tip-title="👥 ${pLbl} detectado" data-tip="Han coincidido en ${pShared} de sus últimas 10 partidas.">👥 ${pLbl}</span>`;
      }
      scoutRowHtml = `<div class="scout-row">${rankPart}${premadePart}</div>`;
    }
    return `<tr>
      <td>
        <div class="enemy-cell-clean"${hoverTipAttr}>
          ${cIcon}
          <div>
            <div><strong class="${isFed ? 'text-bad' : ''}">${isTopFed ? '🔥 ' : ''}${e.champion}</strong> <span class="dmg-tag ${dmgClass}" data-tip-title="Perfil de daño · ${dmg}" data-tip="${dmg === 'AP' ? 'Daño principalmente Mágico (AP): se mitiga con Resistencia Mágica.' : 'Daño principalmente Físico (AD): se mitiga con Armadura.'}">${dmg}</span></div>
            ${scoutRowHtml}
          </div>
        </div>
      </td>
      <td>${e.kills}/${e.deaths}/${e.assists}</td>
      <td>${e.cs}</td>
      <td>${itemsCellHtml}</td>
    </tr>`;
  }).join('');
    wrap.innerHTML = `<table><thead><tr><th>Rival</th><th>K/D/A</th><th>CS</th><th>Ítems</th></tr></thead><tbody>${rows}</tbody></table>`;
  }

  // Franja ultra-compacta de 1 línea: TU EQUIPO (solo rango + 👥 Dúo/Premade, anti-tilt, respeta Modo Streamer)
  const allyStrip = document.getElementById('live-allies-strip');
  if (allyStrip) {
    const otherAllies = (live.allies || []).filter(a => a && !a.is_me).slice(0, 4);
    const hasAnyAllyInfo = otherAllies.some(a => a.scout || a.is_streamer_mode || a.is_bot);
    if (otherAllies.length > 0 && hasAnyAllyInfo) {
      const shortRank = (r) => {
        if (!r || r === 'Sin rango') return 'Unrk';
        return String(r)
          .replace(/^Platino\b/i, 'Plat.')
          .replace(/^Esmeralda\b/i, 'Esm.')
          .replace(/^Diamante\b/i, 'Diam.')
          .replace(/^Gran Maestro\b/i, 'GM')
          .replace(/^Maestro\b/i, 'Mast.')
          .replace(/^Retador\b/i, 'Chall.')
          .replace(/^Hierro\b/i, 'Hie.')
          .replace(/^Bronce\b/i, 'Bro.');
      };
      // Agrupar aliados en premade para mostrar "Dúo con X" en tooltip
      const pmPartners = {};
      otherAllies.forEach(a => {
        const g = a.scout && a.scout.premade_group;
        if (g) {
          if (!pmPartners[g]) pmPartners[g] = [];
          pmPartners[g].push(a.champion || 'Aliado');
        }
      });
      const chipsHtml = otherAllies.map(a => {
        const ico = a.champion_icon
          ? `<img class="ally-strip-ico" src="${a.champion_icon}" alt="${a.champion}" loading="lazy" />`
          : '';
        if (a.is_bot) {
          return `<span class="ally-chip" data-tip-title="${a.champion}" data-tip="Aliado controlado por IA (Bot).">${ico}<span class="ally-rank muted">Bot</span></span>`;
        }
        if (a.is_streamer_mode) {
          return `<span class="ally-chip" data-tip-title="${a.champion} · Modo Streamer" data-tip="Perfil oculto por Modo Streamer (respetamos privacidad, 0 consultas a Riot API).">${ico}<span class="ally-rank muted">🔒</span></span>`;
        }
        const sc = a.scout;
        if (!sc) {
          return `<span class="ally-chip" data-tip-title="${a.champion}" data-tip="Consultando rango aliado...">${ico}<span class="ally-rank muted">--</span></span>`;
        }
        const tierCls = sc.tier || 'unranked';
        const rankFull = sc.rank || 'Sin rango';
        const rankShort = shortRank(rankFull);
        const wrTip = (sc.wr !== null && sc.wr !== undefined && sc.games > 0) ? ` · ${sc.wr}% WR (${sc.games}p)` : '';
        let pmBadge = '';
        let pmTip = '';
        if (sc.premade_group) {
          const pg = Number(sc.premade_group) === 2 ? 2 : 1;
          const pSize = Number(sc.premade_size || 2);
          const pShared = Number(sc.premade_shared || 2);
          const mates = (pmPartners[sc.premade_group] || []).filter(c => c !== a.champion);
          const mateTxt = mates.length ? ` con ${mates.join(', ')}` : '';
          const pLbl = pSize >= 3 ? `Prem.${pSize}` : 'Dúo';
          pmBadge = `<span class="ally-pm-pill ally-pm-g${pg}">👥 ${pLbl}</span>`;
          pmTip = ` · ${pSize >= 3 ? 'Premade' : 'Dúo'}${mateTxt} (${pShared}/10 partidas compartidas)`;
        }
        const fullTip = `${a.champion} · ${rankFull}${wrTip}${pmTip}`.replace(/"/g, '&quot;');
        return `<span class="ally-chip" data-tip-title="Tu Equipo · ${a.champion}" data-tip="${fullTip}">${ico}<span class="ally-rank scout-rank ${tierCls}">${rankShort}</span>${pmBadge}</span>`;
      }).join('');
      allyStrip.innerHTML = `<span class="allies-strip-lbl">TU EQUIPO</span><div class="allies-strip-chips">${chipsHtml}</div>`;
      allyStrip.classList.remove('hidden');
    } else {
      allyStrip.classList.add('hidden');
      allyStrip.innerHTML = '';
    }
  }

  // 📌 Plan Pre-Partida (100% estático desde Champ Select, cero IA/recálculo en vivo)
  const pgBox = document.getElementById('live-pregame-plan-box');
  const pgHdr = document.getElementById('live-pregame-plan-hdr');
  const pgList = document.getElementById('live-pregame-plan-list');
  const pgItems = Array.isArray(data.pregame_plan) ? data.pregame_plan.filter(Boolean).slice(0, 2) : [];
  const pgOpp = String(data.pregame_opponent || '').trim();
  if (pgBox && pgList) {
    if (!isAramLive && pgItems.length > 0) {
      if (pgHdr) pgHdr.textContent = pgOpp ? `📌 Plan Pre-Partida · vs. ${pgOpp}` : '📌 Plan Pre-Partida';
      pgBox.setAttribute('data-tip-title', 'Plan Pre-Partida (Estático)');
      pgBox.setAttribute('data-tip', 'Claves conceptuales preparadas en Champ Select antes de entrar a la partida (100% pasivo, sin recálculo en vivo).');
      pgList.innerHTML = pgItems.map(txt => `<li>${txt}</li>`).join('');
      pgBox.classList.remove('hidden');
    } else {
      pgBox.classList.add('hidden');
      pgList.innerHTML = '';
    }
  }
}

let _lastBlockSig = '';
let _lastIdleDashSig = '';

function renderTrainingMissionCard(mission, mode = 'perfil') {
  if (!mission || mission.status === 'unsupported_queue') return '';
  const esc = (s) => String(s || '').replace(/"/g, '&quot;');
  const unitFor = (mk) => ({
    deaths: ' muertes/p',
    cs_min: ' CS/m',
    vspm: ' vis/m',
    pinks: ' pinks/p',
    kp: '% KP',
  }[mk] || '');
  const qName = mission.queue || 'Solo/Dúo';
  const qArg = esc(qName).replace(/'/g, "\\'");

  if (mission.status === 'collecting_baseline') {
    const v = Number(mission.valid_games || 0);
    const minG = Number(mission.min_games || 5);
    const pct = Math.min(100, Math.round((v / Math.max(1, minG)) * 100));
    if (mode === 'history') {
      return `<div class="hm-row">
        <span class="hm-title">🎯 Misión Prioritaria (5p)</span>
        <span class="muted">${mission.message || `Recopilando línea base: ${v}/${minG} partidas válidas.`}</span>
      </div>`;
    }
    return `<div class="plan-box mission-card">
      <div class="mission-top">
        <span class="label" style="margin:0;color:#fde68a;">🎯 Misión Prioritaria · Línea Base</span>
        <span class="pill pill-subtle" style="font-size:0.72rem;padding:2px 8px;">${v}/${minG} válidas</span>
      </div>
      <div class="mission-bar-track"><div class="mission-bar-fill base" style="width:${pct}%;"></div></div>
      <div class="muted" style="font-size:0.8rem;margin-top:6px;">${mission.message || `Recopilando línea base en ${mission.role_es || ''} (${qName}): llevas ${v}/${minG} partidas válidas.`}</div>
    </div>`;
  }

  if (mission.status === 'completed_cycle' && mission.last_closed) {
    const cl = mission.last_closed;
    const resMap = {
      completed: { cls: 'pill-green', lbl: '✅ Cumplida' },
      completed_passive_warning: { cls: 'pill-gold', lbl: '⚠️ Cumplida (muy pasivo)' },
      improved: { cls: 'pill-cyan', lbl: '📈 Mejoraste' },
      retry: { cls: 'pill-danger', lbl: '🔄 Reintentar' },
    };
    const rm = resMap[cl.result] || resMap.retry;
    const dSign = Number(cl.delta) > 0 ? '+' : '';
    const histItems = (mission.history || []).slice(1, 6);
    const histHtml = histItems.length
      ? `<details class="mission-hist-details"><summary>Ver misiones anteriores (${histItems.length})</summary>
          <div class="mission-hist-list">${histItems.map(h => {
            const hm = resMap[h.result] || resMap.retry;
            return `<div class="mh-item"><span>${h.role_es} · ${h.metric_label}: <strong>${h.before_avg} → ${h.during_avg}</strong></span><span class="pill ${hm.cls}" style="font-size:0.68rem;padding:1px 6px;">${hm.lbl}</span></div>`;
          }).join('')}</div>
        </details>`
      : '';
    const clUnit = unitFor(cl.metric_key);
    if (mode === 'history') {
      return `<div class="hm-row">
        <span class="hm-title">🎯 Misión 5/5 cerrada (${cl.role_es} · ${cl.metric_label})</span>
        <span class="hm-metric">Antes <strong>${cl.before_avg}${clUnit}</strong> → Durante <strong>${cl.during_avg}${clUnit}</strong> (${dSign}${cl.delta})</span>
        <span class="pill ${rm.cls}" style="font-size:0.72rem;padding:2px 8px;">${rm.lbl}</span>
        <button type="button" class="mission-btn-renew" onclick="renewTrainingMission('${qArg}')">✨ Iniciar nueva misión</button>
      </div>`;
    }
    return `<div class="plan-box mission-card closed">
      <div class="mission-top">
        <span class="label" style="margin:0;color:#fde68a;">🎯 Misión 5/5 Completada · ${cl.role_es}</span>
        <span class="pill ${rm.cls}" style="font-size:0.72rem;padding:2px 8px;">${rm.lbl}</span>
      </div>
      <div class="mission-title">${cl.title}</div>
      <div class="mission-compare">
        <span>Antes: <strong>${cl.before_avg}${clUnit}</strong></span>
        <span class="muted">→</span>
        <span>Durante (5p): <strong>${cl.during_avg}${clUnit}</strong></span>
        <span class="muted">(${dSign}${cl.delta})</span>
      </div>
      ${cl.anti_gaming_note ? `<div class="mission-ag-warn">⚠️ ${cl.anti_gaming_note}</div>` : ''}
      <div class="mission-actions-row">
        <button type="button" class="mission-btn-renew" onclick="renewTrainingMission('${qArg}')">✨ Iniciar nueva misión</button>
      </div>
      ${histHtml}
    </div>`;
  }

  const act = mission.active;
  if (!act) return '';
  const prog = Number(act.progress || 0);
  const tot = Number(act.target_games || 5);
  const pct = Math.min(100, Math.round((prog / Math.max(1, tot)) * 100));
  const counted = Array.isArray(act.counted_matches) ? act.counted_matches : [];
  const perGameLbl = String(act.metric_label || '').replace(/\/p$/i, '').trim() || 'Valor';
  const targetVal = Number(act.target_value);
  const lowerBetter = String(act.direction || '') === 'lower_better';
  const dotsHtml = Array.from({ length: tot }, (_, i) => {
    const m = counted[i];
    if (m) {
      const mVal = Number(m.value);
      const metGoal = Number.isFinite(mVal) && Number.isFinite(targetVal)
        ? (lowerBetter ? mVal <= targetVal : mVal >= targetVal)
        : true;
      const dotCls = metGoal ? 'ok' : 'miss';
      const statusTxt = metGoal ? '✓ Cumplió' : '✗ No cumplió';
      const tip = esc(`${m.champ || 'Partida'} (${m.date || ''}) · ${perGameLbl}: ${m.value} · ${statusTxt}`);
      return `<span class="mission-dot ${dotCls}" data-tip-title="Partida ${i + 1}/5" data-tip="${tip}"></span>`;
    }
    return `<span class="mission-dot empty" data-tip="Partida ${i + 1}/5 pendiente"></span>`;
  }).join('');
  const helpQHtml = `<span class="mission-help-q" data-tip-title="¿Cómo funciona la Misión 5p?" data-tip="Elige 1 hábito prioritario de tu rol principal y congela la meta durante 5 clasificatorias válidas. Al cerrar 5/5 compara tu Antes vs. Durante.">?</span>`;

  const pendCount = Number(mission.pending_live_count || act.pending_live_count || 0);
  const pendHtml = pendCount > 0
    ? `<div class="mission-pend-note">⏳ ${pendCount} pendiente(s) de confirmar vía Match-V5</div>`
    : '';
  const roleBtnHtml = (mission.role_changed && mission.current_primary_role_es)
    ? `<button type="button" class="mission-btn-role" onclick="renewTrainingMission('${qArg}', '${esc(mission.current_primary_role)}', '${esc(mission.current_primary_role_es)}')">↻ Cambiar a ${mission.current_primary_role_es}</button>`
    : '';
  const actUnit = unitFor(act.metric_key);
  const curAvgTxt = (act.current_avg !== null && act.current_avg !== undefined)
    ? ` · Prom. actual: <strong>${act.current_avg}${actUnit}</strong>`
    : '';
  const stepTip = 'La Misión 5p es tu primer escalón alcanzable hacia la meta de tu siguiente liga (se congela durante las 5 partidas).';

  if (mode === 'history') {
    return `<div class="hm-row">
      <span class="hm-title" data-tip-title="Misión escalonada (5 partidas)" data-tip="${stepTip}">🎯 Misión ${prog}/${tot} (${act.role_es})${helpQHtml}</span>
      <span class="hm-metric">${act.title}${curAvgTxt}</span>
      <span class="mission-dots">${dotsHtml}</span>
      ${pendCount > 0 ? `<span class="mission-row-pill pend">⏳ ${pendCount} pend.</span>` : ''}
      ${roleBtnHtml}
    </div>`;
  }

  return `<div class="plan-box mission-card">
    <div class="mission-top">
      <span class="label" style="margin:0;color:#fde68a;">🎯 Misión Prioritaria · ${act.role_es} (${qName})${helpQHtml}</span>
      <span class="pill pill-gold" style="font-size:0.72rem;padding:2px 8px;" data-tip-title="Misión escalonada (5 partidas)" data-tip="${stepTip}">${prog}/${tot}</span>
    </div>
    <div class="mission-title">${act.title}</div>
    <div class="mission-sub muted" data-tip-title="Cómo se calcula" data-tip="${stepTip}">Línea base (${act.baseline_games || 5}p): <strong>${act.baseline_value}${actUnit}</strong>${curAvgTxt} · ${act.tier_summary || ''}</div>
    <div class="mission-bar-track"><div class="mission-bar-fill" style="width:${pct}%;"></div></div>
    <div class="mission-footer-row">
      <div class="mission-dots">${dotsHtml}</div>
      ${roleBtnHtml}
    </div>
    ${pendHtml}
  </div>`;
}

async function toggleDraftPremade5(enabled) {
  try {
    await fetch('/api/draft-premade', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ premade_5: Boolean(enabled) }),
    });
    await fetchState();
  } catch (err) {
    console.warn('Error cambiando Premade 5:', err);
  }
}

async function renewTrainingMission(queueName, targetRole = '', targetRoleEs = '') {
  if (targetRole && targetRoleEs) {
    const ok = window.confirm(`¿Reiniciar tu Misión Prioritaria de ${queueName} para enfocarte en ${targetRoleEs}? Tu historial de misiones completadas se conservará.`);
    if (!ok) return;
  }
  try {
    const res = await fetch('/api/mission/renew', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ queue: queueName || 'Solo/Dúo', target_role: targetRole || '' }),
    });
    if (res.ok) {
      _lastBlockSig = '';
      _lastIdleDashSig = '';
      await fetchState();
    }
  } catch (err) {
    console.warn('Error renovando misión:', err);
  }
}

function renderBlock(block) {
  if (!block) return;
  const sig = JSON.stringify(block);
  if (sig === _lastBlockSig) return;
  _lastBlockSig = sig;
  const activeQ = block.queue || selectedQueue || 'Solo/Dúo';
  const mHist = block.training_mission;
  window._lastBlockTrainingMission = mHist || null;
  const mBadgeEl = document.getElementById('mission-hist-badge');
  if (mBadgeEl) {
    if (mHist && mHist.status === 'active' && mHist.active) {
      mBadgeEl.textContent = `🎯 Misión 5p · ${mHist.active.progress}/5`;
      mBadgeEl.setAttribute('data-tip-title', `Misión Prioritaria (${mHist.active.role_es})`);
      mBadgeEl.setAttribute('data-tip', mHist.active.title || '');
      mBadgeEl.classList.remove('hidden');
    } else if (mHist && mHist.status === 'completed_cycle' && mHist.last_closed) {
      mBadgeEl.textContent = '🎯 Misión 5/5 · Lista';
      mBadgeEl.setAttribute('data-tip-title', 'Ciclo de 5 partidas completado');
      mBadgeEl.setAttribute('data-tip', `Antes ${mHist.last_closed.before_avg} → Durante ${mHist.last_closed.during_avg}`);
      mBadgeEl.classList.remove('hidden');
    } else if (mHist && mHist.status === 'collecting_baseline') {
      mBadgeEl.textContent = `🎯 Línea base · ${mHist.valid_games || 0}/5`;
      mBadgeEl.setAttribute('data-tip-title', 'Recopilando línea base');
      mBadgeEl.setAttribute('data-tip', mHist.message || '');
      mBadgeEl.classList.remove('hidden');
    } else {
      mBadgeEl.classList.add('hidden');
    }
  }
  const histStripEl = document.getElementById('history-mission-strip');
  if (histStripEl) {
    const stripHtml = renderTrainingMissionCard(mHist, 'history');
    if (stripHtml) {
      histStripEl.innerHTML = stripHtml;
      histStripEl.classList.remove('hidden');
    } else {
      histStripEl.classList.add('hidden');
      histStripEl.innerHTML = '';
    }
  }
  document.getElementById('total-games-label').textContent = `${block.total_games} partidas (${activeQ})`;

  const qc = block.queue_counts || {};
  const tabMap = [
    ['Solo/Dúo', 'qtab-soloduo', 'qcnt-soloduo'],
    ['Flexible', 'qtab-flex', 'qcnt-flex'],
    ['Normal', 'qtab-normal', 'qcnt-normal'],
    ['ARAM', 'qtab-aram', 'qcnt-aram'],
  ];
  tabMap.forEach(([qName, tabId, cntId]) => {
    const tEl = document.getElementById(tabId);
    const cEl = document.getElementById(cntId);
    if (tEl) tEl.classList.toggle('active', activeQ === qName);
    if (cEl) cEl.textContent = `(${qc[qName] || 0})`;
  });

  const lvlBadge = document.getElementById('adaptive-level-badge');
  const rollBar = document.getElementById('rolling-9-bar');
  if (block.adaptive) {
    const a = block.adaptive;
    const shortTier = String(a.name || 'Oro').replace(/^Nivel\s*\d+\s*·\s*/i, '').trim();
    if (lvlBadge) {
      if (activeQ === 'ARAM') {
        lvlBadge.textContent = 'Metas: ARAM';
        lvlBadge.setAttribute('data-tip-title', 'Metas activas (ARAM)');
        lvlBadge.setAttribute('data-tip', 'En ARAM evaluamos únicamente Muertes (≤ 9) y Participación en peleas (≥ 65% KP).');
      } else {
        lvlBadge.textContent = `Metas: ${shortTier}`;
        lvlBadge.setAttribute('data-tip-title', `Metas activas (${shortTier})`);
        lvlBadge.setAttribute('data-tip', `Objetivos por partida calibrados a tu rango: ≤ ${a.max_deaths} muertes · ≥ ${a.min_cs} CS/m (carrileros) · ≥ ${a.min_kp}% KP. Cumple 2 series seguidas para subir de nivel.`);
      }
      lvlBadge.removeAttribute('title');
    }
    const scopeRows = (historyScope === 'all' && Array.isArray(block.all_games) && block.all_games.length)
      ? block.all_games
      : (block.last_3 || []);
    if (rollBar && scopeRows.length > 0) {
      const sn = scopeRows.length;
      const avgDs = (scopeRows.reduce((acc, g) => acc + (Number(g.D) || 0), 0) / sn).toFixed(2);
      const avgKps = (scopeRows.reduce((acc, g) => acc + (Number(g.KP) || 0), 0) / sn).toFixed(1);
      const farmRows = scopeRows.filter(g => !['Support', 'SUP', 'Soporte'].includes(String(g.Rol || '')));
      const avgCss = farmRows.length
        ? (farmRows.reduce((acc, g) => acc + (Number(g.CS_min) || 0), 0) / farmRows.length).toFixed(2)
        : null;
      const scopeTag = historyScope === 'all'
        ? `Historial (${sn} ${activeQ === 'Normal' || activeQ === 'ARAM' ? 'partidas' : 'rankeds'} · ${activeQ})`
        : `Serie actual (últimas ${sn} · ${activeQ})`;
      if (activeQ === 'ARAM') {
        rollBar.textContent = `${scopeTag}: ${avgDs} muertes · ${avgKps}% KP (Meta ARAM: ≤9 D · ≥65% KP)`;
        rollBar.removeAttribute('data-tip');
      } else if (avgCss === null) {
        rollBar.textContent = `${scopeTag}: ${avgDs} muertes · ${avgKps}% KP (Meta liga ${shortTier}: ≤${a.max_deaths} D · ≥${a.min_kp}% KP)`;
        rollBar.setAttribute('data-tip-title', `Meta de liga (${shortTier}) vs. Misión 5p`);
        rollBar.setAttribute('data-tip', `La Meta liga (${shortTier}) es la referencia objetivo de tu siguiente rango; tu Misión 5p es el primer escalón alcanzable hacia esa meta.`);
      } else {
        rollBar.textContent = `${scopeTag}: ${avgDs} muertes · ${avgCss} CS/m · ${avgKps}% KP (Meta liga ${shortTier}: ≤${a.max_deaths} D · ≥${a.min_cs} CS/m · ≥${a.min_kp}% KP)`;
        rollBar.setAttribute('data-tip-title', `Meta de liga (${shortTier}) vs. Misión 5p`);
        rollBar.setAttribute('data-tip', `La Meta liga (${shortTier}) es la referencia objetivo de tu siguiente rango; tu Misión 5p es el primer escalón alcanzable hacia esa meta.`);
      }
      rollBar.classList.remove('hidden');
    } else if (rollBar) {
      rollBar.classList.add('hidden');
    }
  }

  const chkEl = document.getElementById('block-checklist');
  if (block.checklist) {
    const c = block.checklist;
    const isAramQ = activeQ === 'ARAM';
    const items = isAramQ
      ? [
          {
            label: 'Muertes (ARAM)',
            htTitle: 'Control de Muertes en ARAM',
            htBody: 'Promedio de muertes en ARAM (meta orientativa ≤ 9 muertes).',
            ok: c.deaths ? c.deaths.ok : true,
            value: c.deaths ? c.deaths.value : '--',
          },
          {
            label: 'KP% (ARAM)',
            htTitle: 'Participación en Peleas',
            htBody: 'En ARAM busca participar en al menos 65% de las kills de tu equipo.',
            ok: c.kp ? c.kp.ok : true,
            value: c.kp ? c.kp.value : '--',
          },
        ]
      : [
          {
            label: 'Campeones',
            htTitle: 'Selección de Campeones',
            htBody: '<strong>Mains:</strong> campeones de tu Pool Activo.<br><strong>Fríos:</strong> campeones con ≤40% WR que te quitan LP.',
            ...c.pool,
          },
          {
            label: 'Muertes',
            htTitle: 'Control de Muertes',
            htBody: 'Promedio de muertes en este bloque comparado con la meta de tu nivel actual.',
            ...c.deaths,
          },
          {
            label: 'Farmeo (CS/m)',
            htTitle: 'Farmeo por Minuto',
            htBody: 'Promedio de súbditos/monstruos por minuto en todos los roles (excepto Soporte).',
            ...c.cs_adc,
          },
          {
            label: 'KP%',
            htTitle: 'Participación en Asesinatos',
            htBody: 'Porcentaje de kills de tu equipo en las que participaste (Kills + Asistencias).',
            ...c.kp,
          },
        ];
    chkEl.innerHTML = items.map(it => `
      <div class="check-item ${it.ok ? 'ok' : 'bad'}" data-tip-title="${String(it.htTitle || '').replace(/"/g, '&quot;')}" data-tip="${String(it.htBody || '').replace(/"/g, '&quot;')}">
        <span>${it.ok ? '✅' : '❌'} ${it.label}</span>
        <span class="check-val">${it.value}</span>
      </div>
    `).join('');
  } else {
    chkEl.innerHTML = '';
  }

  const adhBadge = document.getElementById('block-adherence-badge');
  if (adhBadge) {
    if (block.adherence_label) {
      adhBadge.textContent = block.adherence_label;
      adhBadge.classList.remove('hidden');
    } else {
      adhBadge.classList.add('hidden');
    }
  }

  // Renderizar mini sección "Memoria del Coach" (coach_memory.json)
  if (block.memory) {
    const mem = block.memory;
    const hotEl = document.getElementById('mem-hot-pool');
    const coldEl = document.getElementById('mem-cold-picks');
    const learnEl = document.getElementById('mem-learning');
    if (hotEl) {
      hotEl.textContent = (mem.hot_pool && mem.hot_pool.length) ? mem.hot_pool.join(', ') : 'Aprendiendo de tus partidas (o configura tus mains en ⚙️ Perfil)';
    }
    const idleBadges = document.getElementById('idle-pool-badges');
    if (idleBadges) {
      if (mem.hot_pool && mem.hot_pool.length) {
        idleBadges.innerHTML = `<span class="badge">🔥 Tu Pool Activo: <strong>${mem.hot_pool.join(', ')}</strong></span>`;
      } else {
        idleBadges.innerHTML = `<span class="badge">🧠 Modo adaptativo: juega cualquier campeón y el coach aprenderá tu pool (o define tus mains en ⚙️ Perfil)</span>`;
      }
    }
    if (coldEl) {
      coldEl.textContent = (mem.cold_picks && mem.cold_picks.length) ? mem.cold_picks.join(', ') : 'Ninguno todavía';
    }
    if (learnEl) {
      learnEl.textContent = mem.learning_summary || '';
    }
  }

  // Gráfico SVG de tendencia (Muertes y CS/m últimas partidas)
  const trendBox = document.getElementById('trend-chart-box');
  const pts = block.trend_points || [];
  if (trendBox && pts.length >= 2) {
    trendBox.classList.remove('hidden');
    const maxD = block.adaptive ? block.adaptive.max_deaths : 4.5;
    const minCs = block.adaptive ? block.adaptive.min_cs : 6.8;
    trendBox.innerHTML = `
      <div class="label">📈 Evolución reciente (${pts.length} partidas · línea punteada = meta)</div>
      <div class="trend-grid">
        ${renderTrendSparkline(pts, 'deaths', 'Muertes por partida (menor es mejor)', '#f87171', maxD, ' D')}
        ${renderTrendSparkline(pts, 'cs_min', 'Farmeo (CS/min)', '#6ee7b7', minCs, ' CS/m')}
        ${renderTrendSparkline(pts, 'kp', 'Participación (KP%)', (getComputedStyle(document.documentElement).getPropertyValue('--accent-text').trim() || '#8ab4f8'), block.adaptive ? block.adaptive.min_kp : 52, '%')}
      </div>
    `;
  } else if (trendBox) {
    trendBox.classList.add('hidden');
  }

  const allBtn = document.getElementById('hscope-all');
  if (allBtn) allBtn.textContent = `Historial completo (${block.total_games || 0})`;

  const rowsToShow = (historyScope === 'all' && Array.isArray(block.all_games) && block.all_games.length)
    ? block.all_games
    : (block.last_3 || []);

  const tbody = document.getElementById('block-table-body');
  if (!rowsToShow || rowsToShow.length === 0) {
    tbody.innerHTML = '<tr><td colspan="12" class="muted center">Aún no hay partidas guardadas. Al terminar tu próxima partida se guardará sola.</td></tr>';
    return;
  }

  tbody.innerHTML = rowsToShow.map((g, idx) => {
    const t = g.tickets;
    let tHtml = '--';
    if (t) {
      if (Array.isArray(t.details) && t.details.length) {
        const iconsHtml = t.details.map(td => {
          const ttl = String(td.label || 'Meta').replace(/"/g, '&quot;');
          const tip = String(td.tip || '').replace(/"/g, '&quot;');
          return `<span class="tk-ico-hit" data-tip-title="${ttl}" data-tip="${tip}">${td.ok ? '✅' : '❌'}</span>`;
        }).join('');
        tHtml = `${iconsHtml} <span class="muted">(${t.passed}/${t.total})</span>`;
      } else {
        tHtml = `${t.icons} <span class="muted">(${t.passed}/${t.total})</span>`;
      }
    }
    const cIcon = g.champion_icon ? `<img class="champ-icon-xs" src="${g.champion_icon}" alt="${g.Champ}" />` : '';
    const matchId = `${g.Fecha}_${g.Champ}_${idx}`.replace(/[^a-zA-Z0-9_-]/g, '');
    const isOpen = expandedMatches.has(matchId);
    const lpRaw = String(g.LP_delta || '').trim();
    const noLpTip = 'El PL exacto se registra automáticamente en cada ranked jugada con EloForge abierto';
    let resCellHtml = '<span class="muted">--</span>';
    if (g.Resultado === 'V') {
      resCellHtml = lpRaw
        ? `<span class="res-lp-badge res-win">Victoria ${lpRaw} PL</span>`
        : `<span class="lp-plus" data-tip-title="Resultado / PL" data-tip="${noLpTip}">Victoria</span>`;
    } else if (g.Resultado === 'D') {
      resCellHtml = lpRaw
        ? `<span class="res-lp-badge res-loss">Derrota ${lpRaw} PL</span>`
        : `<span class="lp-minus" data-tip-title="Resultado / PL" data-tip="${noLpTip}">Derrota</span>`;
    } else if (lpRaw) {
      const isLoss = lpRaw.startsWith('-');
      const lbl = isLoss ? 'Derrota' : 'Victoria';
      resCellHtml = `<span class="res-lp-badge ${isLoss ? 'res-loss' : 'res-win'}">${lbl} ${lpRaw} PL</span>`;
    }
    const gr = g.grade || 'B';
    const grCls = gr.startsWith('S') ? 'mgrade-s' : (gr === 'A' ? 'mgrade-a' : (gr === 'C' ? 'mgrade-c' : 'mgrade-b'));
    const hasNote = Boolean(g.note && (g.note.text || (Array.isArray(g.note.tags) && g.note.tags.length)));
    const noteBadge = hasNote ? ' <span class="note-badge-ico" data-tip="Partida con nota guardada en tu bitácora">📝</span>' : '';
    const mRowBadge = g.mission_tag === 'counted'
      ? ' <span class="mission-row-pill ok" data-tip="Esta partida contó en tu Misión Prioritaria (5p)">✓ Misión</span>'
      : (g.mission_tag === 'pending'
        ? ' <span class="mission-row-pill pend" data-tip="Snapshot en vivo esperando confirmación vía Match-V5">⏳ Pend.</span>'
        : '');
    const isAramRow = String(g.Cola || '').toUpperCase() === 'ARAM';
    const hasVis = !isAramRow && g.Vision !== '' && g.Vision !== null && g.Vision !== undefined;
    const isMatchV5Det = Boolean(g.detail && g.detail.source === 'match_v5');
    const hasConfirmedPinks = !isAramRow && g.Pinks !== '' && g.Pinks !== null && g.Pinks !== undefined && (isMatchV5Det || Number(g.Pinks) > 0);
    let visCellHtml = '<span class="muted">--</span>';
    if (hasVis) {
      const pinkPart = hasConfirmedPinks ? ` <span class="hist-vis-pink">· ${g.Pinks}p</span>` : ' <span class="muted" style="font-size:0.75rem;">vis</span>';
      visCellHtml = `${g.Vision}${pinkPart}`;
    }
    return `
      <tr class="match-row-click" onclick="toggleMatchDetail('${matchId}')">
        <td>${g.Fecha}</td>
        <td><span class="hist-champ-cell">${cIcon}<strong>${g.Champ}</strong>${noteBadge}${mRowBadge}</span></td>
        <td class="num-col"><span class="role-tag">${formatRoleLabel(g.Rol)}</span></td>
        <td class="num-col"><span class="mgrade ${grCls}" data-tip-title="Nota FORGE (${gr})" data-tip="Calificación EloForge (S+ a C) unificada con la escala FORGE (/100) del detalle 5v5.">${gr}</span></td>
        <td class="num-col">${resCellHtml}</td>
        <td class="num-col"><span class="k-num">${g.K}</span> / <span class="d-num">${g.D}</span> / <span class="a-num">${g.A}</span></td>
        <td class="num-col">${g.CS_min}</td>
        <td class="num-col">${g.KP}%</td>
        <td class="num-col">${visCellHtml}</td>
        <td class="num-col">${g.Duracion_min} min</td>
        <td class="num-col">${tHtml}</td>
        <td class="arr-col muted">
          <span class="hist-row-actions">
            <button type="button" class="hist-del-btn" onclick="deleteHistoryMatch(event, '${String(g.match_key || '').replace(/'/g, "\\'")}', '${String(g.Fecha || '').replace(/'/g, "\\'")}', '${String(g.Champ || '').replace(/'/g, "\\'")}')" data-tip="Eliminar esta partida del historial local">🗑️</button>
            <span id="md-arr-${matchId}">${isOpen ? '▴' : '▾'}</span>
          </span>
        </td>
      </tr>
      <tr id="md-row-${matchId}" class="match-detail-row ${isOpen ? '' : 'hidden'}">
        <td colspan="12">${renderMatchDetailHtml(g, matchId)}</td>
      </tr>
    `;
  }).join('');
}

async function deleteHistoryMatch(ev, matchKey, fecha, champ) {
  if (ev) ev.stopPropagation();
  const ok = window.confirm(`¿Eliminar la partida de ${champ} (${fecha}) de tu historial local?\n\nNo volverá a importarse automáticamente.`);
  if (!ok) return;
  try {
    const res = await fetch('/api/delete-match', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ match_key: matchKey, fecha, champ }),
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok && data.ok) {
      _lastBlockSig = '';
      _lastIdleDashSig = '';
      fetchState();
    }
  } catch (e) {}
}

async function markBootsInMissionSlot() {
  try {
    await fetch('/api/mark-boots-mission', { method: 'POST' });
    fetchState();
  } catch (e) {}
}

async function clearLastMatchSnapshot() {
  try {
    await fetch('/api/clear-last-match', { method: 'POST' });
    await fetchState();
  } catch (e) {}
}

async function fetchState() {
  try {
    const res = await fetch(`/api/state?queue=${encodeURIComponent(selectedQueue)}&dash_queue=${encodeURIComponent(selectedDashQueue)}`);
    const data = await res.json();

    updateMuteButton(data.voice && data.voice.muted);
    processVoiceEvents(data.voice);
    document.getElementById('last-updated').textContent = data.last_updated || '--:--:--';

    const patchPill = document.getElementById('patch-pill');
    if (patchPill && data.patch && data.patch.label) {
      patchPill.textContent = data.patch.label;
      patchPill.title = `Riot Data Dragon ${data.patch.version} (es_MX)`;
    }

    const gPill = document.getElementById('gemini-pill');
    if (gPill) {
      gPill.textContent = data.gemini_enabled ? '✨ Gemini Activo' : 'Motor Experto Local';
      gPill.className = 'pill ' + (data.gemini_enabled ? 'pill-cyan' : 'pill-subtle');
    }

    // Navegación limpia de 4 pestañas estilo Porofessor + cambio automático en vivo
    const demoExitBtn = document.getElementById('demo-exit-pill');
    if (demoExitBtn) demoExitBtn.classList.toggle('hidden', !data.demo_mode);

    const liveCsDot = document.getElementById('nav-live-cs');
    const liveIgDot = document.getElementById('nav-live-ig');
    if (liveCsDot) liveCsDot.classList.toggle('hidden', !(data.phase === 'CHAMP_SELECT' && !data.demo_mode));
    if (liveIgDot) liveIgDot.classList.toggle('hidden', !(data.phase === 'IN_GAME' && !data.demo_mode));

    if (data.phase !== _lastKnownPhase) {
      if (data.phase === 'CHAMP_SELECT') activeMainTab = 'champ';
      else if (data.phase === 'IN_GAME') activeMainTab = 'live';
      else if (_lastKnownPhase === 'IN_GAME' && activeMainTab === 'live') activeMainTab = 'history';
      else if (_lastKnownPhase === 'CHAMP_SELECT' && activeMainTab === 'champ') activeMainTab = 'perfil';
      _lastKnownPhase = data.phase;
    }

    ['perfil', 'champ', 'live', 'history'].forEach(t => {
      const b = document.getElementById(`ntab-${t}`);
      if (b) b.classList.toggle('active', activeMainTab === t);
    });

    const pill = document.getElementById('phase-pill');
    const modePill = document.getElementById('mode-pill');
    const secIdle = document.getElementById('section-idle');
    const secCs = document.getElementById('section-champ-select');
    const emptyCs = document.getElementById('empty-champ-select');
    const secLive = document.getElementById('section-live-game');
    const emptyLive = document.getElementById('empty-live-game');
    const secHist = document.getElementById('section-block');

    secIdle.classList.add('hidden');
    secCs.classList.add('hidden');
    if (emptyCs) emptyCs.classList.add('hidden');
    secLive.classList.add('hidden');
    if (emptyLive) emptyLive.classList.add('hidden');
    if (secHist) secHist.classList.add('hidden');
    modePill.classList.add('hidden');
    document.body.classList.toggle('in-match-phase', data.phase === 'CHAMP_SELECT' || data.phase === 'IN_GAME');

    const hasSavedDraftInGame = data.phase === 'IN_GAME' && data.last_champ_select && data.last_champ_select_advice;
    const isIdleSavedCs = data.phase === 'IDLE' && !data.demo_mode && Boolean(data.last_champ_select && data.last_champ_select_advice);
    const isIdleSavedLive = data.phase === 'IDLE' && !data.demo_mode && Boolean(data.last_in_game && data.last_in_game.live_game && data.last_in_game.live_build);

    const csLastBar = document.getElementById('cs-last-match-bar');
    const csLastBadge = document.getElementById('cs-last-match-badge');
    const liveLastBar = document.getElementById('live-last-match-bar');
    const liveLastBadge = document.getElementById('live-last-match-badge');
    if (csLastBar) csLastBar.classList.add('hidden');
    if (liveLastBar) liveLastBar.classList.add('hidden');

    if (data.phase === 'CHAMP_SELECT') {
      pill.textContent = data.demo_mode ? 'Vista de ejemplo · Champ Select' : 'Selección de Campeones';
      pill.className = 'pill pill-gold';
      renderChampSelect(data);
    } else if (data.phase === 'IN_GAME') {
      pill.textContent = data.demo_mode ? 'Vista de ejemplo · En Partida' : 'En Partida (Vivo)';
      pill.className = 'pill pill-green';
      if (data.live_game && data.live_game.is_ranked_eligible === false) {
        const qLbl = data.live_game.queue_label || data.live_game.mode_label || 'ARAM';
        modePill.textContent = qLbl === 'Práctica' ? 'Modo Práctica · No guarda' : `${qLbl} · Pestaña propia`;
        modePill.classList.remove('hidden');
      }
      if (hasSavedDraftInGame) {
        renderChampSelect({
          ...data,
          champ_select: { ...data.last_champ_select, my_champ_locked: true },
          champ_select_advice: data.last_champ_select_advice,
          draft_counterpick: null,
          ban_recommendation: null,
        });
        const detRoleEl = document.getElementById('cs-detected-role');
        if (detRoleEl && !detRoleEl.textContent.includes('📌')) {
          detRoleEl.textContent = `📌 Draft de esta partida · ${detRoleEl.textContent}`;
        }
      }
      renderLiveGame(data);
    } else {
      pill.textContent = 'Esperando Cliente LoL';
      pill.className = 'pill pill-idle';
      if (isIdleSavedCs) {
        renderChampSelect({
          ...data,
          champ_select: { ...data.last_champ_select, my_champ_locked: true },
          champ_select_advice: data.last_champ_select_advice,
          draft_counterpick: data.last_draft_counterpick || null,
          ban_recommendation: data.last_ban_recommendation || null,
        });
        const csChamp = data.last_champ_select.my_champ || '';
        if (csLastBadge) csLastBadge.textContent = csChamp ? `📌 Última partida · ${csChamp}` : '📌 Última partida';
        if (csLastBar) csLastBar.classList.remove('hidden');
      }
      if (isIdleSavedLive) {
        const lig = data.last_in_game;
        renderLiveGame({
          ...data,
          live_game: lig.live_game,
          live_build: lig.live_build,
          live_checklist: lig.live_checklist,
          micro_challenge: lig.micro_challenge,
        });
        const lgChamp = (lig.live_game && lig.live_game.me && lig.live_game.me.champion) ? lig.live_game.me.champion : '';
        if (liveLastBadge) liveLastBadge.textContent = lgChamp ? `📌 Última partida · ${lgChamp}` : '📌 Última partida';
        if (liveLastBar) liveLastBar.classList.remove('hidden');
      }
    }
    // Ocultar botones LCU de Champ Select que solo aplican en vivo (durante IN_GAME o snapshot post-partida IDLE)
    const hideCsLiveActions = Boolean(hasSavedDraftInGame || isIdleSavedCs);
    ['btn-apply-spells', 'btn-apply-runes'].forEach(bid => {
      const bEl = document.getElementById(bid);
      if (bEl) bEl.classList.toggle('hidden', hideCsLiveActions);
    });
    const csItemBtn = document.getElementById('btn-cs-apply-itemset');
    if (csItemBtn) csItemBtn.classList.toggle('hidden', Boolean(hasSavedDraftInGame || isIdleSavedCs));
    const liveItemBtn = document.getElementById('btn-apply-itemset');
    if (liveItemBtn) liveItemBtn.classList.toggle('hidden', Boolean(isIdleSavedLive));
    if (isIdleSavedLive) {
      const liveItemSt = document.getElementById('apply-itemset-status');
      if (liveItemSt) { liveItemSt.classList.add('hidden'); liveItemSt.textContent = ''; }
    }

    // Siempre mantener el dashboard de Perfil y el Historial actualizados en memoria
    renderIdleDashboard(data.profile_dashboard);
    maybeAutoAnalyzeProfile(data.profile_dashboard);
    renderBlock(data.block);

    // Mostrar únicamente la pestaña activa
    if (activeMainTab === 'perfil') {
      secIdle.classList.remove('hidden');
    } else if (activeMainTab === 'champ') {
      if (data.phase === 'CHAMP_SELECT' || hasSavedDraftInGame || isIdleSavedCs) secCs.classList.remove('hidden');
      else if (emptyCs) emptyCs.classList.remove('hidden');
    } else if (activeMainTab === 'live') {
      if (data.phase === 'IN_GAME' || isIdleSavedLive) secLive.classList.remove('hidden');
      else if (emptyLive) emptyLive.classList.remove('hidden');
    } else if (activeMainTab === 'history') {
      if (secHist) secHist.classList.remove('hidden');
    }

    const tiltBox = document.getElementById('anti-tilt-banner');
    if (tiltBox && data.anti_tilt_banner) {
      tiltBox.classList.remove('hidden');
      document.getElementById('anti-tilt-text').textContent = data.anti_tilt_banner;
    } else if (tiltBox) {
      tiltBox.classList.add('hidden');
    }
  } catch (e) {
    // Silencioso si el servidor está reiniciando
  }
}

function getRankCrestStyle(rankLabel) {
  const rk = String(rankLabel || '').toLowerCase();
  const base = 'https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-static-assets/global/default/images/ranked-emblem/emblem-';
  if (rk.includes('retador') || rk.includes('challenger')) return { img: `${base}challenger.png`, color: '#fde68a', label: 'RETADOR' };
  if (rk.includes('gran maestro') || rk.includes('grandmaster')) return { img: `${base}grandmaster.png`, color: '#f87171', label: 'GRAN MAESTRO' };
  if (rk.includes('maestro') || rk.includes('master')) return { img: `${base}master.png`, color: '#d8b4fe', label: 'MAESTRO' };
  if (rk.includes('diamante') || rk.includes('diamond')) return { img: `${base}diamond.png`, color: '#93c5fd', label: 'DIAMANTE' };
  if (rk.includes('esmeralda') || rk.includes('emerald')) return { img: `${base}emerald.png`, color: '#6ee7b7', label: 'ESMERALDA' };
  if (rk.includes('platino') || rk.includes('platinum')) return { img: `${base}platinum.png`, color: '#7dd3fc', label: 'PLATINO' };
  if (rk.includes('oro') || rk.includes('gold')) return { img: `${base}gold.png`, color: '#e5c07b', label: 'ORO' };
  if (rk.includes('plata') || rk.includes('silver')) return { img: `${base}silver.png`, color: '#cbd5e1', label: 'PLATA' };
  if (rk.includes('bronce') || rk.includes('bronze')) return { img: `${base}bronze.png`, color: '#fdba74', label: 'BRONCE' };
  if (rk.includes('hierro') || rk.includes('iron')) return { img: `${base}iron.png`, color: '#a1a1aa', label: 'HIERRO' };
  return { img: `${base}iron.png`, color: '#9e9eb1', label: 'SIN RANGO' };
}

function renderRadarHexSvg(gpi) {
  if (!Array.isArray(gpi) || gpi.length !== 6) return '';
  const cx = 105, cy = 95, R = 64;
  const ptAt = (i, frac) => {
    const ang = -Math.PI / 2 + (i * Math.PI) / 3;
    return [cx + R * frac * Math.cos(ang), cy + R * frac * Math.sin(ang)];
  };
  const rings = [0.33, 0.66, 1.0].map(f => {
    const pts = [0,1,2,3,4,5].map(i => ptAt(i, f).map(n => n.toFixed(1)).join(',')).join(' ');
    return `<polygon points="${pts}" fill="none" stroke="rgba(255,255,255,0.1)" stroke-width="1" />`;
  }).join('');
  const axes = [0,1,2,3,4,5].map(i => {
    const [x, y] = ptAt(i, 1.0);
    return `<line x1="${cx}" y1="${cy}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="rgba(255,255,255,0.08)" stroke-width="1" />`;
  }).join('');
  const polyPts = gpi.map((p, i) => ptAt(i, Math.max(0.15, Math.min(1, (Number(p.val) || 0) / 100))).map(n => n.toFixed(1)).join(',')).join(' ');
  const labels = gpi.map((p, i) => {
    const [lx, ly] = ptAt(i, 1.24);
    return `<text x="${lx.toFixed(1)}" y="${(ly + 3).toFixed(1)}" text-anchor="middle" fill="#9e9eb1" font-size="10" font-weight="700">${p.label}</text>`;
  }).join('');
  const dots = gpi.map((p, i) => {
    const [dx, dy] = ptAt(i, Math.max(0.15, Math.min(1, (Number(p.val) || 0) / 100)));
    return `<circle cx="${dx.toFixed(1)}" cy="${dy.toFixed(1)}" r="3.5" fill="#fde68a"><title>${p.label}: ${p.val}/100</title></circle>`;
  }).join('');
  return `<svg class="gpi-svg" viewBox="0 0 210 190">
    ${rings}${axes}
    <polygon points="${polyPts}" fill="rgba(217,168,78,0.28)" stroke="#d9a84e" stroke-width="2" />
    ${dots}${labels}
  </svg>`;
}

function renderIdleDashboard(prof) {
  const grid = document.getElementById('idle-dashboard-grid');
  const emptyBox = document.getElementById('idle-empty-box');
  if (!grid || !emptyBox) return;
  const sig = JSON.stringify(prof || null);
  if (sig === _lastIdleDashSig) return;
  _lastIdleDashSig = sig;
  if (!prof) {
    grid.classList.add('hidden');
    emptyBox.classList.remove('hidden');
    return;
  }
  grid.classList.remove('hidden');
  emptyBox.classList.add('hidden');

  const atEl = document.getElementById('dash-analyzed-at');
  if (atEl) {
    if (_flexQueueNotice) {
      atEl.textContent = _flexQueueNotice;
      atEl.style.color = '#fca5a5';
    } else {
      atEl.textContent = prof.analyzed_at ? `Act. ${prof.analyzed_at}` : '';
      atEl.style.color = '';
    }
  }

  const splashEl = document.getElementById('dash-splash-bg');
  if (splashEl) {
    splashEl.style.backgroundImage = prof.main_champ_splash ? `url('${prof.main_champ_splash}')` : 'none';
  }

  const flexEl = document.getElementById('dash-flex-row');
  if (flexEl) flexEl.classList.add('hidden');

  const gpiRow = document.getElementById('dash-gpi-row');
  if (gpiRow && Array.isArray(prof.gpi) && prof.gpi.length === 6) {
    const kpi = prof.kpis || {};
    const fallbackTips = {
      Combate: { full: 'Combate', sub: 'KDA · KP%', tip: `KDA promedio: ${kpi.kda || '--'} (${prof.avg_kills}/${prof.avg_deaths}/${prof.avg_assists}).` },
      Farmeo: { full: 'Farmeo', sub: 'CS/m', tip: `Promedio actual: ${prof.avg_cs_min} CS/min.` },
      Utilidad: { full: 'Utilidad', sub: 'KP% · Oro', tip: `KP% promedio: ${kpi.kp || 0}%.` },
      'Superv.': { full: 'Supervivencia', sub: 'Muertes', tip: `Promedias ${prof.avg_deaths} muertes/p.` },
      Visión: { full: 'Visión', sub: 'VSPM · Pinks', tip: `Visión: ${prof.avg_vision_score || 0} · ${prof.avg_pinks} Pinks/p.` },
      Impacto: { full: 'Impacto', sub: 'Daño · Oro', tip: `Aportas ${kpi.dmg_share || 0}% del daño y ${kpi.gold_share || 0}% del oro.` },
      Winrate: { full: 'Winrate', sub: 'WR%', tip: `Ganaste el ${prof.recent_wr}% de tus últimas ${prof.games_analyzed || 0} partidas.` },
    };
    const barsHtml = prof.gpi.map(p => {
      const col = p.val >= 75 ? '#2ecc71' : (p.val >= 50 ? '#d9a84e' : '#e84057');
      const fb = fallbackTips[p.label] || { full: p.label, sub: '', tip: `Puntaje: ${p.val}/100.` };
      const fullName = p.full || fb.full;
      const subName = p.sub || fb.sub;
      const tipText = String(p.tip || fb.tip || '').replace(/"/g, '&quot;').replace(/\n/g, '&#10;');
      const subSpan = subName ? ` <span class="gpi-sub">(${subName})</span>` : '';
      return `<div class="gpi-bar-line" data-tip-title="${fullName} · ${p.val}/100" data-tip="${tipText}">
        <span class="gpi-lbl-wrap"><span class="gpi-lbl-main">${fullName}</span>${subSpan}</span>
        <div class="dbar-track"><div class="dbar-fill" style="width:${p.val}%;background:${col};"></div></div>
        <strong style="text-align:right;color:${col};font-variant-numeric:tabular-nums;">${p.val}<span class="muted" style="font-size:0.68rem;">/100</span></strong>
      </div>`;
    }).join('');
    const metaSub = (prof.gpi_meta && prof.gpi_meta.subtitle)
      ? `<div class="gpi-meta-note">${prof.gpi_meta.subtitle}</div>`
      : '';
    gpiRow.innerHTML = `${metaSub}<div class="gpi-body-grid">${renderRadarHexSvg(prof.gpi)}<div class="gpi-bars">${barsHtml}</div></div>`;
  }

  const kpiEl = document.getElementById('dash-kpi-strip');
  if (kpiEl && prof.kpis) {
    const k = prof.kpis;
    const isSupDash = formatRoleLabel(prof.main_role) === 'SUP';
    const filterBadge = prof.role_filter_label
      ? `<div class="role-filter-note" style="grid-column:1/-1;">🎯 Métricas de Hero y KPIs: <strong>${prof.role_filter_label}</strong></div>`
      : '';
    const tiles = [
      { v: k.dmg_share > 0 ? `${k.dmg_share}%` : '--', l: '% Daño Equipo' },
      { v: k.gold_share > 0 ? `${k.gold_share}%` : '--', l: '% Oro Equipo' },
      { v: k.dpm > 0 ? `${k.dpm}` : '--', l: 'Daño / min' },
      { v: k.gpm > 0 ? `${k.gpm}` : '--', l: 'Oro / min' },
      { v: k.vision > 0 ? `${k.vision}` : `${prof.avg_pinks} Pinks`, l: isSupDash ? 'Visión (SUP)' : 'Visión' },
      { v: `${k.kda}`, l: 'KDA' },
    ];
    kpiEl.innerHTML = filterBadge + tiles.map(t => `<div class="kpi-tile"><div class="kpi-val">${t.v}</div><div class="kpi-lbl">${t.l}</div></div>`).join('');
  }

  const crest = getRankCrestStyle(prof.rank_label);
  const avatarHtml = prof.profile_icon
    ? `<div class="summoner-avatar-wrap">
         <img class="summoner-avatar" src="${prof.profile_icon}" alt="${prof.riot_id}" />
         ${prof.summoner_level ? `<span class="summoner-lvl-badge">${prof.summoner_level}</span>` : ''}
       </div>`
    : '';
  const isSupHero = formatRoleLabel(prof.main_role) === 'SUP';
  const roleGamesCnt = prof.role_filtered ? (prof.role_games || prof.games_analyzed || 0) : (prof.games_analyzed || 0);
  const visTxt = Number(prof.avg_vision_score) > 0
    ? `${prof.avg_vision_score} vis · ${prof.avg_pinks} Pinks/p`
    : `${prof.avg_pinks} Pinks/p`;
  const midStatTxt = isSupHero
    ? `${(prof.kpis && prof.kpis.kp) ? prof.kpis.kp : 0}% KP`
    : `${prof.avg_cs_min} CS/m`;
  const rankLabelHtml = String(prof.rank_label || 'Sin clasificar')
    .replace(/\(([^)]+)\)/g, '<span class="rank-lp-nowrap">($1)</span>');
  const seasonRecHtml = prof.ranked_record
    ? `<span class="rank-lp-nowrap">Temp.: ${String(prof.ranked_record).replace(/\s*\(([^)]+)\)/, ' · $1')}</span>`
    : (prof.queue_analyzed || '');
  const filterChipHtml = prof.role_filter_label
    ? `<span class="role-basis-pill">${prof.role_filter_label}</span>`
    : '';
  const donutTipBody = [
    `Base: ${prof.role_filter_label || `${roleGamesCnt} partidas`}`,
    `Récord de temporada: ${prof.ranked_record || '--'}`,
    `Promedios: K/D/A ${prof.avg_kills} / ${prof.avg_deaths} / ${prof.avg_assists}`,
    `${isSupHero ? `KP%: ${(prof.kpis && prof.kpis.kp) || 0}%` : `Farmeo: ${prof.avg_cs_min} CS/m`} · Visión: ${visTxt}`,
  ].join('\n');
  document.getElementById('dash-rank-hero').innerHTML = `
    <div class="rank-crest-img-wrap">
      <img class="rank-crest-img" src="${crest.img}" alt="${crest.label}" loading="lazy" />
    </div>
    <div style="flex:1;min-width:190px;">
      <div style="display:flex;align-items:center;gap:12px;">
        ${avatarHtml}
        <div style="min-width:0;">
          <div class="rank-hero-title" style="color:${crest.color};">${rankLabelHtml}</div>
          <div class="muted" style="font-size:0.86rem;margin-top:2px;">${seasonRecHtml}</div>
        </div>
      </div>
      <div style="margin-top:8px;font-size:0.93rem;display:flex;align-items:center;flex-wrap:wrap;gap:6px;">
        <span><span class="k-num">${prof.avg_kills}</span> / <span class="d-num">${prof.avg_deaths}</span> / <span class="a-num">${prof.avg_assists}</span><span class="muted"> · ${midStatTxt} · ${visTxt}</span></span>
        ${filterChipHtml}
      </div>
    </div>
    ${renderDonutSvg(prof.recent_wr, `Últ. ${roleGamesCnt}p`, `Winrate reciente (${prof.recent_wr}%)`, donutTipBody)}
  `;

  const styleEl = document.getElementById('dash-style-line');
  if (styleEl) {
    let inner = '';
    if (prof.player_style && prof.player_style.archetype) {
      const ps = prof.player_style;
      const styleBody = (ps.current_style && ps.what_to_improve)
        ? `<div class="style-split-row"><span class="style-tag-cur" data-tip-title="Tu estilo actual" data-tip="Patrón de juego detectado en tus partidas recientes de tu rol principal.">Tu estilo actual:</span> ${ps.current_style}</div>
           <div class="style-split-row"><span class="style-tag-imp" data-tip-title="Qué mejorar" data-tip="Ajuste prioritario para subir tu consistencia e impacto en tu rol principal.">Qué mejorar:</span> ${ps.what_to_improve}</div>`
        : `<div class="muted" style="font-size:0.86rem;margin-top:4px;">${ps.tactical_note || ''}</div>`;
      inner += `<div class="plan-box" style="margin-bottom:10px;padding:12px 14px;">
        <div style="font-weight:700;font-size:0.95rem;color:var(--accent-text);">${ps.archetype}</div>
        ${styleBody}
      </div>`;
    }
    styleEl.innerHTML = inner;
  }
  // Subir 🎯 Misión Prioritaria (X/5) justo debajo del Hero de rango y encima del Radar GPI
  const missionSlotEl = document.getElementById('dash-mission-slot');
  if (missionSlotEl) {
    const mHtml = prof.training_mission ? renderTrainingMissionCard(prof.training_mission, 'perfil') : '';
    missionSlotEl.innerHTML = mHtml;
    missionSlotEl.classList.toggle('hidden', !mHtml);
  }

  const rolePill = document.getElementById('dash-role-pill');
  if (rolePill) {
    const mainLbl = formatRoleLabel(prof.main_role);
    rolePill.textContent = `MAIN ${mainLbl}`;
    rolePill.setAttribute('data-tip-title', `Rol Principal · ${mainLbl}`);
    rolePill.setAttribute('data-tip', 'Tus métricas del Hero, Radar GPI y Misión 5p se aíslan a este rol para evitar distorsión por autofills.');
  }
  const secRolePill = document.getElementById('dash-sec-role-pill');
  const dashSecRole = prof.secondary_role || (Array.isArray(prof.roles_breakdown) && prof.roles_breakdown.length >= 2 && Number(prof.roles_breakdown[1].games) >= 2 ? prof.roles_breakdown[1].role : null);
  if (secRolePill) {
    if (dashSecRole && formatRoleLabel(dashSecRole) !== formatRoleLabel(prof.main_role)) {
      const secLbl = formatRoleLabel(dashSecRole);
      secRolePill.textContent = `SEC ${secLbl}`;
      secRolePill.setAttribute('data-tip-title', `Rol Secundario · ${secLbl}`);
      secRolePill.setAttribute('data-tip', 'Segundo rol más jugado en esta cola (no altera las métricas calibradas de tu rol principal).');
      secRolePill.classList.remove('hidden');
    } else {
      secRolePill.classList.add('hidden');
    }
  }

  // Etiquetas visuales del jugador calibradas estrictamente al primary_role (cero fuga de autofills)
  const tags = [];
  const champs = prof.champions || [];
  const mainRoleTag = formatRoleLabel(prof.main_role);
  const isSupTag = mainRoleTag === 'SUP';
  const isJgTag = mainRoleTag === 'JG';
  champs.filter(c => c.tier === 'hot' && (!c.role || formatRoleLabel(c.role) === mainRoleTag)).slice(0, 3).forEach(c => {
    tags.push({
      cls: 'ptag ptag-good',
      txt: `Loco por ${c.champ}`,
      tip: `${c.champ} (${mainRoleTag}): ${c.wr_pct}% WR en ${c.games} partidas (${c.kda} KDA). Uno de tus mejores picks para subir.`,
    });
  });
  if (!isSupTag) {
    const goodCsTh = isJgTag ? 6.4 : 7.0;
    const lowCsTh = isJgTag ? 5.6 : 6.5;
    if (Number(prof.avg_cs_min) >= goodCsTh) {
      tags.push({ cls: 'ptag ptag-good', txt: `Buen farmeo (${prof.avg_cs_min} CS/m)`, tip: `Superas ${goodCsTh} CS/min en ${mainRoleTag}, generando ventaja constante de oro.` });
    } else if (Number(prof.avg_cs_min) > 0 && Number(prof.avg_cs_min) < lowCsTh) {
      tags.push({ cls: 'ptag ptag-warn', txt: 'Farmeo mejorable', tip: `Tu promedio en ${mainRoleTag} es ${prof.avg_cs_min} CS/m. Prioriza oleadas/campamentos seguros en mid game.` });
    }
  }

  if (Number(prof.avg_deaths) <= 4.5) {
    tags.push({ cls: 'ptag ptag-good', txt: 'Buena supervivencia', tip: `Promedias solo ${prof.avg_deaths} muertes/p en ${mainRoleTag}. Muy buen posicionamiento.` });
  } else if (Number(prof.avg_deaths) >= 6.0) {
    tags.push({ cls: 'ptag ptag-bad', txt: `Muertes altas (${prof.avg_deaths}/p)`, tip: `Promedias ${prof.avg_deaths} muertes/p en ${mainRoleTag} y regalas ventaja de oro.` });
  }

  const goodPinkTh = isSupTag ? 3.0 : 1.5;
  const lowPinkTh = isSupTag ? 1.8 : 0.8;
  if (Number(prof.avg_pinks) >= goodPinkTh) {
    tags.push({ cls: 'ptag ptag-good', txt: 'Buen control de visión', tip: `Compras ${prof.avg_pinks} Centinelas de Control por partida en ${mainRoleTag}.` });
  } else if (Number(prof.avg_pinks) < lowPinkTh) {
    tags.push({ cls: 'ptag ptag-warn', txt: 'Pocos Pinks', tip: `Promedias ${prof.avg_pinks} Pinks/p en ${mainRoleTag}. Compra al menos 1 antes de cada Dragón.` });
  }

  champs.filter(c => c.tier === 'cold' && (!c.role || formatRoleLabel(c.role) === mainRoleTag)).slice(0, 2).forEach(c => {
    tags.push({
      cls: 'ptag ptag-bad',
      txt: `Evitar ${c.champ}`,
      tip: `${c.champ} (${mainRoleTag}): solo ${c.wr_pct}% WR en ${c.games} partidas. Te está haciendo perder LP.`,
    });
  });
  if (Number(prof.loss_streak) >= 3) {
    tags.push({ cls: 'ptag ptag-bad', txt: `Mala racha (${prof.loss_streak}D)`, tip: 'Llevas 3 o más derrotas seguidas recientes. Considera una pausa de 10 minutos.' });
  }

  document.getElementById('dash-player-tags').innerHTML = tags
    .map(t => {
      const cleanTip = String(t.tip || '').replace(/<[^>]+>/g, '').replace(/"/g, '&quot;');
      const cleanTxt = String(t.txt || '').replace(/"/g, '&quot;');
      return `<span class="${t.cls}" data-tip-title="${cleanTxt}" data-tip="${cleanTip}">${t.txt}</span>`;
    })
    .join('');

  // Barras visuales de Top Campeones con rol, métrica clave por rol y acordeón desplegable (1 a la vez)
  _openTopChampIdx = null;
  document.getElementById('dash-champ-bars').innerHTML = champs.slice(0, 5).map((c, idx) => {
    const img = c.icon ? `<img class="champ-icon-sm" src="${c.icon}" alt="${c.champ}" />` : '';
    const wr = Math.max(0, Math.min(100, Number(c.wr_pct) || 0));
    const barColor = wr >= 55 ? '#2ecc71' : (wr >= 48 ? '#5383e8' : '#e84057');
    const txtColor = wr >= 55 ? 'k-num' : (wr <= 45 ? 'd-num' : '');
    const estLp = c.est_lp !== undefined ? Number(c.est_lp) : ((Number(c.wins) || 0) - (Number(c.losses) || 0)) * 20;
    const lpSign = estLp > 0 ? `+${estLp}` : `${estLp}`;
    const lpCls = estLp > 0 ? 'lp-plus' : (estLp < 0 ? 'lp-minus' : 'muted');
    const rawRole = c.role || prof.main_role || 'ADC';
    const rShort = formatRoleLabel(rawRole) === 'JUNGLA' ? 'JG' : formatRoleLabel(rawRole);
    const isSup = rShort === 'SUP';
    const deathsChip = `<span class="champ-sub-tip" data-tip-title="Muertes por partida" data-tip="Promedio de muertes por partida con ${c.champ} (${c.avg_deaths} muertes/p).">${c.avg_deaths}D</span>`;
    const keyMetric = isSup
      ? `${c.avg_vision ?? '--'} vis · ${deathsChip}`
      : `${c.avg_cs} CS/m · ${deathsChip}`;
    const dpmTxt = c.avg_dpm ? `${c.avg_dpm}` : '--';
    const gpmTxt = c.avg_gpm ? `${c.avg_gpm}` : '--';
    const dmgTxt = c.avg_dmg_share ? `${c.avg_dmg_share}%` : '--';
    const kpTxt = c.avg_kp ? `${c.avg_kp}%` : '--';
    const pinksTxt = c.avg_pinks !== undefined ? `${c.avg_pinks}` : '--';
    return `<div class="champ-bar-wrap">
      <div class="champ-bar-row champ-bar-clean" onclick="toggleTopChampDetail(${idx})" title="Clic para ver DPM, GPM, % Daño, KP% y Pinks/p">
        <div class="champ-bar-left-clean">
          ${img}
          <div class="champ-bar-meta">
            <div class="champ-bar-title-row">
              <span class="champ-bar-name">${c.champ}</span>
              <span class="champ-role-pill">${rShort}</span>
            </div>
            <div class="champ-bar-sub">${c.games}p · ${c.kda} KDA · ${keyMetric}</div>
          </div>
        </div>
        <div class="champ-bar-right-clean">
          <div class="champ-bar-wr-col">
            <span class="champ-bar-wr ${txtColor}">${wr}%</span>
            <span class="champ-lp-tag ${lpCls}">${lpSign} PL</span>
          </div>
          <span id="top-champ-arr-${idx}" class="champ-acc-arr muted">▾</span>
        </div>
        <div class="champ-wr-underline"><div style="width:${wr}%;background:${barColor};"></div></div>
      </div>
      <div id="top-champ-det-${idx}" class="champ-acc-detail hidden">
        <span data-tip-title="Daño por Minuto (DPM)" data-tip="Promedio de daño a campeones por minuto con ${c.champ}."><strong>${dpmTxt}</strong> DPM</span>
        <span data-tip-title="Oro por Minuto (GPM)" data-tip="Promedio de oro generado por minuto con ${c.champ}."><strong>${gpmTxt}</strong> GPM</span>
        <span data-tip-title="% de Daño del Equipo" data-tip="Porcentaje del daño total de tu equipo aportado con ${c.champ}."><strong>${dmgTxt}</strong> Daño</span>
        <span data-tip-title="Participación en Kills (KP%)" data-tip="Porcentaje de kills del equipo donde participaste con ${c.champ}."><strong>${kpTxt}</strong> KP%</span>
        <span data-tip-title="Centinelas de Control (Pinks/p)" data-tip="Promedio de wards de control comprados por partida con ${c.champ}."><strong>${pinksTxt}</strong> Pinks/p</span>
      </div>
    </div>`;
  }).join('');

  // Gráfico de Progreso de PL interactivo (con ejes claros, área degradada y tarjeta flotante instantánea con Elo + PL)
  const lpChartEl = document.getElementById('dash-lp-chart');
  const lpPts = prof.lp_progress || [];
  if (lpChartEl && lpPts.length >= 2) {
    lpChartEl.classList.remove('hidden');
    const vals = lpPts.map(p => Number(p.cum_lp) || 0);
    const minV = Math.min(...vals, 0) - 12;
    const maxV = Math.max(...vals, 0) + 12;
    const span = Math.max(24, maxV - minV);
    const w = 520, h = 96, padL = 44, padR = 14, padT = 12, padB = 18;
    const step = (w - padL - padR) / (vals.length - 1);
    const coords = vals.map((v, i) => [
      padL + i * step,
      padT + ((maxV - v) / span) * (h - padT - padB),
      lpPts[i],
      i,
    ]);
    const poly = coords.map(c => `${c[0].toFixed(1)},${c[1].toFixed(1)}`).join(' ');
    const areaPts = `${padL},${h - padB} ${poly} ${(w - padR).toFixed(1)},${h - padB}`;
    const zeroY = padT + ((maxV - 0) / span) * (h - padT - padB);
    const lastNet = vals[vals.length - 1];
    const lineCol = lastNet >= 0 ? '#2ecc71' : '#e84057';
    const areaCol = lastNet >= 0 ? 'rgba(46,204,113,0.16)' : 'rgba(232,64,87,0.16)';
    const rankShort = String(prof.rank_label || 'Sin rango');
    window._lpChartData = { coords, rankShort, w };

    const dots = coords.map(c => {
      const p = c[2];
      const idx = c[3];
      const dCol = p.win ? '#2ecc71' : '#e84057';
      return `<circle class="lp-dot-hit" cx="${c[0].toFixed(1)}" cy="${c[1].toFixed(1)}" r="4.2" fill="${dCol}" stroke="#18181d" stroke-width="1.2"
        onmouseenter="showLpHover(${idx})" onmouseleave="hideLpHover()" />`;
    }).join('');

    lpChartEl.innerHTML = `
      <div class="lp-chart-wrap">
        <div id="lp-hover-card" class="lp-hover-card hidden"></div>
        <div class="trend-header">
          <span>📈 Progreso de PL · <strong>${rankShort}</strong> (últimas ${lpPts.length} rankeds)</span>
          <strong style="color:${lineCol};">Balance: ${lastNet >= 0 ? '+' : ''}${lastNet} PL</strong>
        </div>
        <svg class="trend-svg" style="height:98px;" viewBox="0 0 ${w} ${h}">
          <line x1="${padL}" y1="${padT}" x2="${w - padR}" y2="${padT}" stroke="rgba(255,255,255,0.06)" />
          <line x1="${padL}" y1="${zeroY.toFixed(1)}" x2="${w - padR}" y2="${zeroY.toFixed(1)}" stroke="rgba(255,255,255,0.22)" stroke-dasharray="4 3" />
          <line x1="${padL}" y1="${h - padB}" x2="${w - padR}" y2="${h - padB}" stroke="rgba(255,255,255,0.08)" />
          ${Math.abs(zeroY - (padT + 4)) >= 11 ? `<text x="${padL - 6}" y="${padT + 4}" text-anchor="end" fill="#9e9eb1" font-size="9">${maxV > 0 ? '+' : ''}${Math.round(maxV)}</text>` : ''}
          <text x="${padL - 6}" y="${zeroY.toFixed(1)}" text-anchor="end" fill="#e5c07b" font-size="9" font-weight="700">0 PL</text>
          ${Math.abs((h - padB) - zeroY) >= 11 ? `<text x="${padL - 6}" y="${h - padB}" text-anchor="end" fill="#9e9eb1" font-size="9">${Math.round(minV)}</text>` : ''}
          <text x="${padL}" y="${h - 3}" text-anchor="start" fill="#9e9eb1" font-size="9">Hace ${lpPts.length}p</text>
          <text x="${w - padR}" y="${h - 3}" text-anchor="end" fill="#9e9eb1" font-size="9">Última partida</text>
          <polygon points="${areaPts}" fill="${areaCol}" />
          <polyline fill="none" stroke="${lineCol}" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round" points="${poly}" />
          ${dots}
        </svg>
      </div>`;
  } else if (lpChartEl) {
    lpChartEl.classList.add('hidden');
  }

  // Tarjeta 3: Roles Principales (5 carriles con barras dobles verde/rojo + WR%)
  const rolesEl = document.getElementById('dash-roles-chart');
  const rolesSub = document.getElementById('dash-roles-sub');
  if (rolesEl) {
    const rb = Array.isArray(prof.roles_breakdown) && prof.roles_breakdown.length > 0
      ? prof.roles_breakdown
      : ['Top', 'Jungla', 'Mid', 'ADC', 'Support'].map(r => ({ role: r, games: 0, wins: 0, losses: 0, wr_pct: 0 }));
    if (rolesSub) rolesSub.textContent = `${prof.games_analyzed || 0} partidas · ${prof.dash_queue === 'flex' ? 'Flexible' : 'Solo/Dúo'}`;
    const maxVal = Math.max(1, ...rb.map(x => Math.max(Number(x.wins) || 0, Number(x.losses) || 0)));
    const ROLE_SVGS = {
      Top: '<svg class="role-svg-ico" viewBox="0 0 24 24" fill="none"><path d="M4 4h12l-3 3H7v6l-3 3V4z" fill="#cbd5e1"/><path d="M20 20H8l3-3h6v-6l3-3v12z" fill="#475569"/><rect x="10" y="10" width="4" height="4" fill="#64748b"/></svg>',
      Jungla: '<svg class="role-svg-ico" viewBox="0 0 24 24" fill="none"><path d="M12 3c-1.5 4.2-2.2 7.5-2 11 1.2 2.2 2 4.5 2 7 0-2.5.8-4.8 2-7 .2-3.5-.5-6.8-2-11z" fill="#cbd5e1"/><path d="M5 7c2.8 2.2 4.3 5 4.5 8.5-2.2-1.4-4-3.7-4.5-8.5zM19 7c-2.8 2.2-4.3 5-4.5 8.5 2.2-1.4 4-3.7 4.5-8.5z" fill="#94a3b8"/></svg>',
      Mid: '<svg class="role-svg-ico" viewBox="0 0 24 24" fill="none"><path d="M4 17L17 4h3v3L7 20H4v-3z" fill="#cbd5e1"/><path d="M4 4h8l-3 3H7v2L4 12V4zm16 16h-8l3-3h2v-2l3-3v8z" fill="#475569"/></svg>',
      ADC: '<svg class="role-svg-ico" viewBox="0 0 24 24" fill="none"><path d="M20 20H8l3-3h6v-6l3-3v12z" fill="#cbd5e1"/><path d="M4 4h12l-3 3H7v6l-3 3V4z" fill="#475569"/><rect x="10" y="10" width="4" height="4" fill="#64748b"/></svg>',
      Support: '<svg class="role-svg-ico" viewBox="0 0 24 24" fill="none"><path d="M12 4l3 4-3 12-3-12 3-4z" fill="#cbd5e1"/><path d="M3 8l6 1-2 5-4-6zm18 0l-6 1 2 5 4-6z" fill="#94a3b8"/></svg>',
    };
    rolesEl.innerHTML = rb.map(r => {
      const g = Number(r.games) || 0;
      const w = Number(r.wins) || 0;
      const l = Number(r.losses) || 0;
      const wr = Number(r.wr_pct) || 0;
      const wH = w > 0 ? Math.max(8, Math.round((w / maxVal) * 82)) : 2;
      const lH = l > 0 ? Math.max(8, Math.round((l / maxVal) * 82)) : 2;
      const wrCol = g === 0 ? 'var(--muted)' : (wr >= 53 ? '#10b981' : (wr < 46 ? '#e84057' : '#f3f4f8'));
      return `<div class="role-col" data-tip-title="${r.role} · ${g} partidas" data-tip="${w}V - ${l}D (${wr.toFixed(1)}% WR)">
        <div class="role-bars-box">
          <div class="role-bar win ${w === 0 ? 'zero' : ''}" style="height:${wH}px;"></div>
          <div class="role-bar loss ${l === 0 ? 'zero' : ''}" style="height:${lH}px;"></div>
        </div>
        ${ROLE_SVGS[r.role] || ''}
        <div class="role-games-num">${g}</div>
        <div class="role-wr-num" style="color:${wrCol};">${g > 0 ? wr.toFixed(1) + '%' : '0.0%'}</div>
      </div>`;
    }).join('');
  }

  // Tarjeta 4: Más Jugado Con (Sinergia de Dúo / Flexible)
  const pwEl = document.getElementById('dash-played-with');
  if (pwEl) {
    const pw = Array.isArray(prof.played_with) ? prof.played_with : [];
    if (pw.length === 0) {
      pwEl.innerHTML = `<div class="pw-empty">Sin compañeros repetidos en tus últimas ${prof.games_analyzed || 20} partidas.<br><span style="font-size:0.78rem;">Cuando juegues en Dúo o Flexible (2+ partidas juntos) aparecerán aquí.</span></div>`;
    } else {
      pwEl.innerHTML = pw.map(p => {
        const wr = Number(p.wr_pct) || 0;
        const wrCol = wr >= 55 ? '#10b981' : (wr < 45 ? '#e84057' : '#f3f4f8');
        const ava = p.icon ? `<img class="pw-avatar" src="${p.icon}" alt="${p.name}" />` : '';
        return `<div class="pw-row" data-tip-title="Sinergia · ${String(p.name || '').replace(/"/g, '&quot;')}" data-tip="Partidas jugadas juntos en esta cola: ${p.wins}V - ${p.losses}D (${wr.toFixed(1)}% WR).">
          <div class="pw-left">
            ${ava}
            <div class="pw-name">${p.name}</div>
          </div>
          <div class="pw-right">
            <span class="muted">${p.wins}V ${p.losses}D</span>
            <span class="muted">·</span>
            <strong style="color:${wrCol};">${wr.toFixed(1)}%</strong>
          </div>
        </div>`;
      }).join('');
    }
  }

  // Tarjeta 4b: Plan de Champion Pool (rellena Columna 3 con tus picks En Forma vs Evitar)
  const poolEl = document.getElementById('dash-pool-plan');
  if (poolEl) {
    const hots = Array.isArray(prof.hot_champs) ? prof.hot_champs : [];
    const colds = Array.isArray(prof.cold_champs) ? prof.cold_champs : [];
    const chips = [
      ...hots.map(c => `<span class="tag-pill tag-good" data-tip-title="Pick En Forma · ${String(c).replace(/"/g, '&quot;')}" data-tip="Campeón con rendimiento positivo en tu historial reciente; priorízalo para escalar PL.">🔥 ${c}</span>`),
      ...colds.map(c => `<span class="tag-pill tag-bad" data-tip-title="Pick Frío · ${String(c).replace(/"/g, '&quot;')}" data-tip="Campeón con bajo winrate reciente que te está restando PL; conviene evitarlo en ranked.">❄️ Evitar: ${c}</span>`),
    ];
    const planTxt = prof.pool_plan || 'Mantén tu pool enfocado en 2–3 campeones principales con más de 50% WR.';
    poolEl.innerHTML = `
      ${chips.length ? `<div class="pool-plan-row">${chips.join('')}</div>` : ''}
      <div class="pool-plan-txt">${planTxt}</div>
    `;
  }

  // Tarjeta 5: Diagnóstico Micro (0–14m) vs. Macro (14m+)
  const mmCard = document.getElementById('dash-micro-macro-card');
  const mmBody = document.getElementById('dash-mm-body');
  const mmBadge = document.getElementById('dash-mm-badge');
  const mm = prof.micro_macro;
  if (mmCard && mmBody && mm) {
    mmCard.classList.remove('hidden');
    const scColor = s => (s >= 72 ? '#10b981' : (s >= 55 ? '#5383e8' : '#e84057'));
    const miCol = scColor(mm.micro_score || 0);
    const maCol = scColor(mm.macro_score || 0);
    const bm = mm.benchmarks || null;
    const cL = bm ? bm.cur_label : 'Tu Elo';
    const nL = bm ? bm.nxt_label : 'Meta';
    const bc = bm ? bm.cur : {};
    const bn = bm ? bm.nxt : {};
    if (mmBadge) {
      mmBadge.textContent = mm.focus_tag || 'Diagnóstico activo';
      mmBadge.className = 'pill ' + ((mm.micro_score < 58 || mm.macro_score < 58) ? 'pill-gold' : 'pill-cyan');
    }
    const cmpColor = (val, curV, nxtV, lowerIsBetter = false) => {
      if (curV === undefined || nxtV === undefined) return '#f3f4f8';
      if (lowerIsBetter) return val <= nxtV ? '#10b981' : (val > curV ? '#e84057' : '#e5c07b');
      return val >= nxtV ? '#10b981' : (val < curV ? '#e84057' : '#e5c07b');
    };
    const bmLine = (curTxt, nxtTxt) => bm
      ? `<div class="mm-bm">${cL}: <span>${curTxt}</span> · ${nL}: <strong>${nxtTxt}</strong></div>`
      : '';

    const gdVal = Number(mm.gd15) || 0;
    const gdSign = gdVal >= 0 ? `+${gdVal}` : `${gdVal}`;
    const gdCol = cmpColor(gdVal, bc.gd15 ?? 0, bn.gd15 ?? 150, false);
    const edCol = cmpColor(Number(mm.early_deaths) || 0, bc.early_deaths ?? 2.2, bn.early_deaths ?? 1.9, true);
    const ldCol = cmpColor(Number(mm.late_deaths) || 0, bc.late_deaths ?? 3.4, bn.late_deaths ?? 3.0, true);
    const sdCol = cmpColor(Number(mm.solo_deaths) || 0, bc.solo_deaths ?? 1.1, bn.solo_deaths ?? 0.9, true);
    const cs10Col = cmpColor(Number(mm.cs10) || 0, bc.cs10 ?? 60, bn.cs10 ?? 66, false);
    const convCol = cmpColor(Number(mm.dmg_gold_ratio) || 0, bc.dmg_gold_ratio ?? 0.98, bn.dmg_gold_ratio ?? 1.02, false);
    const roleVis = mm.role_vision !== undefined ? mm.role_vision : (prof.avg_vision_score || 0);
    const roleKp = mm.role_kp !== undefined ? mm.role_kp : (prof.kpis ? prof.kpis.kp : 0);
    const visCol = cmpColor(Number(roleVis) || 0, bc.vision ?? 21, bn.vision ?? 23, false);
    const turCol = cmpColor(Number(mm.turret_dmg) || 0, bc.turret_dmg ?? 3000, bn.turret_dmg ?? 3400, false);
    const kpCol = cmpColor(Number(roleKp) || 0, bc.kp ?? 58, bn.kp ?? 61, false);
    const roleAss = mm.role_assists !== undefined ? mm.role_assists : (prof.avg_assists || 0);
    const asCol = cmpColor(Number(roleAss) || 0, bc.assists ?? 11.0, bn.assists ?? 12.5, false);

    const microBox1 = mm.is_sup
      ? `<div class="mm-box" data-tip-title="Asistencias por partida (total)" data-tip="Promedio ${cL}: ${bc.assists ?? 11.0} · Meta ${nL}: ${bn.assists ?? 12.5}+ asistencias totales por partida."><div class="mm-val" style="color:${asCol};">${roleAss}</div><div class="mm-lbl">Asist./p (total)</div>${bmLine(bc.assists ?? '11.0', bn.assists ?? '12.5')}</div>`
      : `<div class="mm-box" data-tip-title="Farmeo al min 10 (${mm.main_role || 'Carril'})" data-tip="Promedio ${cL}: ${bc.cs10 ?? 60} · Meta ${nL}: ${bn.cs10 ?? 66}+ CS."><div class="mm-val" style="color:${cs10Col};">${mm.cs10}</div><div class="mm-lbl">CS@10</div>${bmLine(bc.cs10 ?? 60, bn.cs10 ?? 66)}</div>`;

    const macroBox2 = mm.is_sup
      ? `<div class="mm-box" data-tip-title="Participación en Kills (Support)" data-tip="Promedio ${cL}: ${bc.kp ?? 53}% · Meta ${nL}: ${bn.kp ?? 58}%+."><div class="mm-val" style="color:${kpCol};">${roleKp}%</div><div class="mm-lbl">KP%</div>${bmLine((bc.kp ?? 53) + '%', (bn.kp ?? 58) + '%')}</div>`
      : `<div class="mm-box" data-tip-title="Conversión de Oro en Daño" data-tip="% Daño dividido por % Oro. Meta ${nL}: ${bn.dmg_gold_ratio ?? 1.02}x+."><div class="mm-val" style="color:${convCol};">${mm.dmg_gold_ratio}x</div><div class="mm-lbl">Daño / Oro</div>${bmLine((bc.dmg_gold_ratio ?? 0.98) + 'x', (bn.dmg_gold_ratio ?? 1.02) + 'x')}</div>`;

    const rolePinksVal = Number(prof.avg_pinks || 0);
    const pkCol = cmpColor(rolePinksVal, bc.pinks ?? 3.0, bn.pinks ?? 4.1, false);
    const macroBox3 = mm.is_sup
      ? `<div class="mm-box" data-tip-title="Centinelas de Control (Pinks/p)" data-tip="Promedio ${cL}: ${bc.pinks ?? 3.0} · Meta ${nL}: ${bn.pinks ?? 4.1}+ Pinks por partida."><div class="mm-val" style="color:${pkCol};">${rolePinksVal}</div><div class="mm-lbl">Pinks/p</div>${bmLine(bc.pinks ?? 3.0, (bn.pinks ?? 4.1) + '+')}</div>`
      : `<div class="mm-box" data-tip-title="Conversión a Objetivos" data-tip="Promedio ${cL}: ${(bc.turret_dmg ?? 3000).toLocaleString()} · Meta ${nL}: ${(bn.turret_dmg ?? 3400).toLocaleString()}."><div class="mm-val" style="color:${turCol};">${(mm.turret_dmg || 0).toLocaleString()}</div><div class="mm-lbl">Daño Torres</div>${bmLine((bc.turret_dmg ?? 3000).toLocaleString(), (bn.turret_dmg ?? 3400).toLocaleString())}</div>`;

    const tlBadgeTxt = mm.tl_games ? ` · Timeline: ${mm.tl_games}p` : '';
    const basisStrip = (mm.role_basis || bm)
      ? `<div class="mm-basis-strip"><span>📊 Base filtrada por rol: <strong>${mm.role_basis || (mm.main_role || 'Principal')}</strong>${tlBadgeTxt}</span><span>🎯 Comparativa: <strong>${bm ? bm.tier_summary : 'Estándar'}</strong></span></div>`
      : '';

    mmBody.innerHTML = `
      ${basisStrip}
      <div class="mm-split">
        <div class="mm-panel">
          <div class="mm-head">
            <span class="mm-title">⚔️ Early Game · Microplay (0–14m)</span>
            <span class="mm-score" style="color:${miCol};">${mm.micro_score}<span class="muted" style="font-size:0.78rem;">/100</span></span>
          </div>
          <div class="mm-bar-bg"><div class="mm-bar-fill" style="width:${mm.micro_score}%;background:${miCol};"></div></div>
          <div class="mm-metrics">
            ${microBox1}
            <div class="mm-box" data-tip-title="Diferencia de Oro al min 15" data-tip="Tu oro menos el de tu rival directo (${mm.tl_games || 8}p). Meta ${nL}: +${bn.gd15 ?? 150}g.">
              <div class="mm-val" style="color:${gdCol};">${gdSign}g</div>
              <div class="mm-lbl">GD@15</div>
              ${bmLine((bc.gd15 ?? 0) + 'g', '+' + (bn.gd15 ?? 150) + 'g')}
            </div>
            <div class="mm-box" data-tip-title="Muertes en Fase de Líneas" data-tip="Promedio ${cL}: ${bc.early_deaths ?? 2.2} · Meta ${nL}: ≤ ${bn.early_deaths ?? 1.9}.">
              <div class="mm-val" style="color:${edCol};">${mm.early_deaths}</div>
              <div class="mm-lbl">Muertes 0–14m</div>
              ${bmLine('≤' + (bc.early_deaths ?? 2.2), '≤' + (bn.early_deaths ?? 1.9))}
            </div>
            <div class="mm-box" data-tip-title="Muertes en Solitario" data-tip="Veces que mueres sin asistencias enemigas. Meta ${nL}: ≤ ${bn.solo_deaths ?? 0.9}.">
              <div class="mm-val" style="color:${sdCol};">${mm.solo_deaths}</div>
              <div class="mm-lbl">Muertes 1v1</div>
              ${bmLine('≤' + (bc.solo_deaths ?? 1.1), '≤' + (bn.solo_deaths ?? 0.9))}
            </div>
          </div>
        </div>

        <div class="mm-panel">
          <div class="mm-head">
            <span class="mm-title">🗺️ Mid & Late Game · Macrogame (14m+)</span>
            <span class="mm-score" style="color:${maCol};">${mm.macro_score}<span class="muted" style="font-size:0.78rem;">/100</span></span>
          </div>
          <div class="mm-bar-bg"><div class="mm-bar-fill" style="width:${mm.macro_score}%;background:${maCol};"></div></div>
          <div class="mm-metrics">
            <div class="mm-box" data-tip-title="Muertes en Mid/Late Game" data-tip="Promedio ${cL}: ${bc.late_deaths ?? 3.4} · Meta ${nL}: ≤ ${bn.late_deaths ?? 3.0}.">
              <div class="mm-val" style="color:${ldCol};">${mm.late_deaths}</div>
              <div class="mm-lbl">Muertes 14m+</div>
              ${bmLine('≤' + (bc.late_deaths ?? 3.4), '≤' + (bn.late_deaths ?? 3.0))}
            </div>
            ${macroBox2}
            ${macroBox3}
            <div class="mm-box" data-tip-title="Control de Visión (${mm.main_role || 'Rol'})" data-tip="Promedio ${cL}: ${bc.vision ?? 21} · Meta ${nL}: ${bn.vision ?? 23}+.">
              <div class="mm-val" style="color:${visCol};">${roleVis}</div>
              <div class="mm-lbl">Visión/p</div>
              ${bmLine(bc.vision ?? 21, bn.vision ?? 23)}
            </div>
          </div>
        </div>
      </div>
      <div class="mm-verdict">🎯 <strong>Veredicto del Coach:</strong> ${mm.verdict || ''}</div>
      ${Array.isArray(mm.stage_plan) && mm.stage_plan.length ? `
        <div class="stage-plan-wrap">
          <div class="stage-plan-head">
            <span class="stage-plan-title">🎯 Plan de Mejora por Etapa</span>
            <span class="muted" style="font-size:0.76rem;">Calibrado a ${mm.main_role || 'tu rol'} · ${bm ? bm.tier_summary : ''}</span>
          </div>
          <div class="stage-plan-grid">
            ${mm.stage_plan.map(st => {
              const cls = `stage-card stage-${st.status || 'solid'}${st.is_top_focus ? ' is-top-focus' : ''}`;
              const bCls = st.status === 'priority' ? 'st-badge-prio' : (st.status === 'improve' ? 'st-badge-imp' : 'st-badge-ok');
              const acts = (st.actions || []).slice(0, 2).map(a => `<li>${a}</li>`).join('');
              const noteHtml = st.note ? `<div class="stage-note">${st.note}</div>` : '';
              const cleanStage = String(st.stage || '').replace(/^[🌅☀️🌙]\s*/u, '');
              return `<div class="${cls}">
                <div class="stage-card-top">
                  <span class="stage-label">${renderStageSvg(st.key)} ${cleanStage}</span>
                  <span class="stage-badge ${bCls}">${st.badge || ''}</span>
                </div>
                <div class="stage-card-title">${st.title || ''}</div>
                <div class="stage-metric">${st.metric_line || ''}</div>
                ${noteHtml}
                <ul class="stage-actions-list">${acts}</ul>
              </div>`;
            }).join('')}
          </div>
        </div>
      ` : ''}
      ${(() => {
        const hm = mm.death_heatmap;
        if (!hm || !Array.isArray(hm.deaths) || hm.deaths.length === 0) return '';
        const cnt = hm.counts || { all: hm.deaths.length, early: 0, mid: 0, late: 0 };
        const tot = Math.max(1, cnt.all || hm.deaths.length);
        const pctE = Math.round(((cnt.early || 0) / tot) * 100);
        const pctM = Math.round(((cnt.mid || 0) / tot) * 100);
        const pctL = Math.max(0, 100 - pctE - pctM);
        const mapUrl = hm.map_url || 'https://ddragon.leagueoflegends.com/cdn/16.24.1/img/map/map11.png';
        const halos = hm.deaths.map(ev => _renderMapHaloHtml(ev)).join('');
        const dots = hm.deaths.map(ev => _renderMapDotHtml(ev, 'death')).join('');
        const topZ = Array.isArray(hm.top_zones) ? hm.top_zones : [];
        const zonesHtml = topZ.map((z, i) => `
          <div class="hm-zone-row">
            <span class="hm-zone-name">${i === 0 ? '🔥 ' : ''}${z.zone}</span>
            <div class="hm-zone-track"><div class="hm-zone-fill" style="width:${z.pct}%;"></div></div>
            <span class="hm-zone-pct">${z.pct}% <span class="muted">(${z.count})</span></span>
          </div>`).join('');
        const insightHtml = (hm.hot_zone && hm.hot_zone.insight)
          ? `<div class="hm-insight-box">🔥 <strong>Zona caliente:</strong> ${hm.hot_zone.insight}</div>`
          : '';
        return `
          <div class="hm-profile-wrap">
            <div class="hm-profile-head">
              <div>
                <span class="stage-plan-title">🗺️ Mapa de Calor de Muertes</span>
                <span class="muted" style="font-size:0.74rem;margin-left:8px;">Últimas ${hm.games || 0}p en ${hm.role || mm.main_role || 'tu rol'} · Grieta del Invocador</span>
              </div>
              <div id="dash-death-map-pills" class="hm-pills">
                <button type="button" class="hm-filter-btn ${_deathMapPhase === 'all' ? 'active' : ''}" data-phase="all" onclick="setDeathMapPhase('all')">Todas (${cnt.all})</button>
                <button type="button" class="hm-filter-btn ${_deathMapPhase === 'early' ? 'active' : ''}" data-phase="early" onclick="setDeathMapPhase('early')">Early (${cnt.early})</button>
                <button type="button" class="hm-filter-btn ${_deathMapPhase === 'mid' ? 'active' : ''}" data-phase="mid" onclick="setDeathMapPhase('mid')">Mid (${cnt.mid})</button>
                <button type="button" class="hm-filter-btn ${_deathMapPhase === 'late' ? 'active' : ''}" data-phase="late" onclick="setDeathMapPhase('late')">Late (${cnt.late})</button>
              </div>
            </div>
            <div class="hm-profile-grid">
              <div id="dash-death-map-canvas" class="hm-canvas" style="background-image:url('${mapUrl}');">
                <div class="hm-darken"></div>
                ${halos}
                ${dots}
              </div>
              <div class="hm-side-summary">
                ${insightHtml}
                <div class="hm-zones-list">${zonesHtml}</div>
                <div class="hm-phase-strip">
                  <span>${renderStageSvg('early')} Early: <strong>${pctE}%</strong></span>
                  <span>${renderStageSvg('mid')} Mid: <strong>${pctM}%</strong></span>
                  <span>${renderStageSvg('late')} Late: <strong>${pctL}%</strong></span>
                </div>
                <div class="muted" style="font-size:0.72rem;">Pasa el mouse sobre cualquier punto rojo para ver minuto, rival y zona exacta.</div>
              </div>
            </div>
          </div>`;
      })()}
    `;
  } else if (mmCard) {
    mmCard.classList.add('hidden');
  }

  // Tarjeta 6: 🎯 Ciclo de Hábito & Progreso Real (v1.3.0 — 100% datos locales, 5 roles)
  const habCard = document.getElementById('dash-habit-cycle-card');
  const habBody = document.getElementById('dash-habit-body');
  const habBadge = document.getElementById('dash-habit-badge');
  const hc = prof.habit_cycle;
  if (habCard && habBody && hc) {
    habCard.classList.remove('hidden');
    if (habBadge) habBadge.textContent = `${hc.queue || 'Solo/Dúo'} · ${hc.role_es || 'ROL'}`;

    const evo = hc.evolution || {};
    const evoHtml = evo.available && Array.isArray(evo.metrics)
      ? `<div class="habit-sub muted">${evo.subtitle || ''}</div>
         <div class="habit-evo-grid">
           ${evo.metrics.map(m => {
             const dCls = m.state === 'good' ? 'hb-good' : (m.state === 'bad' ? 'hb-bad' : 'hb-flat');
             const arr = m.state === 'good' ? '▲ ' : (m.state === 'bad' ? '▼ ' : '');
             const halfN = Number(evo.half || 0);
             const lowerNote = m.lower_better ? ' En Muertes/p, ▼ rojo indica que subieron las muertes y ▲ verde que bajaron.' : '';
             const evoTip = `Últimas ${halfN}p vs. ${halfN}p anteriores de tu historial local: ${m.recent} vs. ${m.previous} (${m.delta}).${lowerNote}`.replace(/"/g, '&quot;');
             return `<div class="habit-evo-box" data-tip-title="${m.label} (${evo.role_es})" data-tip="${evoTip}">
               <div class="habit-evo-lbl">${m.label}</div>
               <div class="habit-evo-val">${m.recent}</div>
               <div class="habit-evo-delta ${dCls}">${arr}${m.delta} <span class="muted">(${m.previous})</span></div>
             </div>`;
           }).join('')}
         </div>`
      : `<div class="habit-empty muted">${evo.subtitle || 'Juega al menos 6 partidas en tu rol principal para ver tu evolución.'}</div>`;

    const mu = hc.matchups || {};
    const fmtMuRow = (it, isBan) => {
      const ico = it.icon ? `<img class="champ-icon-xs" src="${it.icon}" alt="${it.champ}" loading="lazy" />` : '';
      const wrCls = isBan ? 'd-num' : 'k-num';
      return `<div class="habit-mu-row">
        <span class="habit-mu-left">${ico}<strong>vs. ${it.champ}</strong></span>
        <span class="habit-mu-right"><span class="muted">${it.wins}V-${it.losses}D</span> <strong class="${wrCls}">(${it.wr_pct}%)</strong></span>
      </div>`;
    };
    let muHtml = '';
    if (mu.has_data) {
      const bans = (mu.ban_candidates || []).map(x => fmtMuRow(x, true)).join('') || '<div class="habit-mu-none muted">Sin rivales con &lt;50% WR (≥2p).</div>';
      const doms = (mu.dominated || []).map(x => fmtMuRow(x, false)).join('') || '<div class="habit-mu-none muted">Sin rivales con ≥50% WR (≥2p).</div>';
      muHtml = `<div class="habit-mu-sec">
        <div class="habit-mu-hdr d-num">🚫 Candidatos a Ban</div>
        ${bans}
      </div>
      <div class="habit-mu-sec" style="margin-top:8px;">
        <div class="habit-mu-hdr k-num">✅ Rivales que dominas</div>
        ${doms}
      </div>`;
    } else {
      muHtml = `<div class="habit-empty muted">${mu.empty_note || 'Se desbloquea al repetir rivales en esta cola.'}</div>`;
    }

    const sh = hc.session_health || {};
    const shCls = sh.status === 'good' ? 'hb-sess-good' : (sh.status === 'bad' ? 'hb-sess-bad' : (sh.status === 'warn' ? 'hb-sess-warn' : 'hb-sess-idle'));
    const sessHtml = `
      <div class="habit-sess-badge ${shCls}">${sh.badge || '⚪ Sesión sin iniciar hoy'}</div>
      <div class="habit-sess-stats">${sh.stats_line || ''}</div>
      <div class="habit-sess-advice">${sh.advice || ''}</div>
    `;

    habBody.innerHTML = `<div class="habit-grid">
      <div class="habit-col">
        <div class="habit-col-title" data-tip-title="Evolución Real" data-tip="Compara la mitad más reciente de tu historial local en tu rol principal contra la mitad anterior.">📈 Evolución Real</div>
        ${evoHtml}
      </div>
      <div class="habit-col">
        <div class="habit-col-title" data-tip-title="Matchups Personales" data-tip="Rivales directos con los que más pierdes (Candidatos a Ban) o más ganas en tu historial local.">⚔️ Tus Matchups Personales</div>
        ${muHtml}
      </div>
      <div class="habit-col">
        <div class="habit-col-title" data-tip-title="Salud de Sesión (4h)" data-tip="Evalúa tu racha y ritmo de partidas en las últimas 4 horas para detectar fatiga o tilt a tiempo.">🔋 Salud de Sesión (4h)</div>
        ${sessHtml}
      </div>
    </div>`;
  } else if (habCard) {
    habCard.classList.add('hidden');
  }
}

function showLpHover(idx) {
  const box = document.getElementById('lp-hover-card');
  const d = window._lpChartData;
  if (!box || !d || !d.coords[idx]) return;
  const [x, , p] = d.coords[idx];
  const pctLeft = Math.max(18, Math.min(82, (x / d.w) * 100));
  const resHtml = p.win ? '<span class="lp-plus">Victoria</span>' : '<span class="lp-minus">Derrota</span>';
  const deltaTxt = p.delta > 0 ? `<span class="lp-plus">+${p.delta} PL</span>` : `<span class="lp-minus">${p.delta} PL</span>`;
  const balTxt = p.cum_lp >= 0 ? `+${p.cum_lp} PL` : `${p.cum_lp} PL`;
  box.style.left = `${pctLeft}%`;
  box.innerHTML = `
    <div style="font-weight:700;color:#fff;margin-bottom:3px;">${p.champ} · ${resHtml}</div>
    <div class="htip-line">Elo actual: <strong style="color:#e5c07b;">${d.rankShort}</strong></div>
    <div class="htip-line">K/D/A: <strong>${p.kda}</strong> · Cambio: ${deltaTxt}</div>
    <div class="htip-line">Balance acumulado: <strong>${balTxt}</strong></div>
  `;
  box.classList.remove('hidden');
}

function hideLpHover() {
  const box = document.getElementById('lp-hover-card');
  if (box) box.classList.add('hidden');
}

function renderSkillGrid(maxStr, lvl13) {
  const grid = document.getElementById('skill-grid');
  if (!grid) return;
  const order = String(maxStr || 'Q > W > E').split('>').map(s => s.trim().toUpperCase());
  const firstMax = order[0] || 'Q';
  const secondMax = order[1] || 'W';
  const l13 = Array.isArray(lvl13) && lvl13.length >= 3 ? lvl13.map(x => String(x).toUpperCase()) : [firstMax, secondMax, order[2] || 'E'];
  // Secuencia estándar Lvl 1..10: [l1, l2, l3, 1st, 1st, R, 1st, 2nd, 1st, 2nd]
  const seq = [l13[0], l13[1], l13[2], firstMax, firstMax, 'R', firstMax, secondMax, firstMax, secondMax];

  let html = '<div class="sk-hdr"></div>';
  for (let lv = 1; lv <= 10; lv++) html += `<div class="sk-hdr">${lv}</div>`;
  ['Q', 'W', 'E', 'R'].forEach(k => {
    html += `<div class="sk-key">${k}</div>`;
    for (let i = 0; i < 10; i++) {
      const hit = seq[i] === k;
      const cls = hit ? (k === 'R' ? 'sk-cell sk-r' : 'sk-cell sk-on') : 'sk-cell';
      html += `<div class="${cls}">${hit ? k : ''}</div>`;
    }
  });
  grid.innerHTML = html;
}

function renderDonutSvg(pct, subLabel, tipTitle, tipBody) {
  const clamped = Math.max(0, Math.min(100, Number(pct) || 0));
  const r = 34;
  const circ = 2 * Math.PI * r;
  const fill = (clamped / 100) * circ;
  const strokeColor = clamped >= 52 ? '#5383e8' : (clamped >= 48 ? '#d9a84e' : '#e84057');
  const tipAttrs = tipBody
    ? ` data-tip-title="${String(tipTitle || '').replace(/"/g, '&quot;')}" data-tip="${String(tipBody).replace(/"/g, '&quot;').replace(/\n/g, '&#10;')}"`
    : '';
  return `
    <div class="donut-wrap"${tipAttrs}>
      <svg viewBox="0 0 82 82">
        <circle cx="41" cy="41" r="${r}" fill="none" stroke="rgba(232,64,87,0.32)" stroke-width="8" />
        <circle cx="41" cy="41" r="${r}" fill="none" stroke="${strokeColor}" stroke-width="8"
          stroke-dasharray="${fill.toFixed(1)} ${circ.toFixed(1)}" stroke-linecap="round" />
      </svg>
      <div class="donut-center">
        <span>${Math.round(clamped)}%</span>
        <span class="donut-sub">${subLabel || 'WR'}</span>
      </div>
    </div>`;
}

function renderProfileAnalysis(a) {
  if (!a || !a.diagnosis) return;
  const d = a.diagnosis;
  document.getElementById('pa-content').classList.remove('hidden');
  const cleanQueue = String(a.queue_analyzed || 'Clasificatoria Solo/Dúo').replace(/OP\.GG.*$/i, 'Clasificatoria Solo/Dúo');
  const isFlexModal = cleanQueue.toLowerCase().includes('flex') || selectedDashQueue === 'flex';
  const modalRank = (isFlexModal && a.flex_rank_label) ? a.flex_rank_label : (a.rank_label || 'Sin clasificar');
  const modalRecord = (isFlexModal && a.flex_record) ? a.flex_record : (a.ranked_record || '');
  const paMainRole = formatRoleLabel(d.primary_role || a.main_role || 'ADC');
  const isSupModal = paMainRole === 'SUP';
  const modalGames = a.role_filtered ? (a.role_games || a.games_analyzed || 0) : (a.games_analyzed || 0);
  const paSecRoleRaw = d.secondary_role || a.secondary_role || null;
  const paSecBadge = (paSecRoleRaw && formatRoleLabel(paSecRoleRaw) !== paMainRole)
    ? `<span class="pill pill-subtle" style="font-size:0.72rem;padding:2px 8px;">SEC ${formatRoleLabel(paSecRoleRaw)}</span>`
    : '';
  const promMidHtml = isSupModal
    ? `· <strong>${a.avg_kp ?? 0}%</strong> KP · <strong>${a.avg_vision_score ?? 0}</strong> vis · <strong>${a.avg_pinks}</strong> Pinks/p`
    : `· <strong>${a.avg_cs_min}</strong> CS/m · <strong>${a.avg_pinks}</strong> Pinks/p`;
  document.getElementById('pa-header-summary').innerHTML = `
    <div class="pa-hero">
      ${renderDonutSvg(a.recent_wr, `Últ. ${modalGames}p`)}
      <div style="flex:1;min-width:220px;">
        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
          <span style="font-size:1.05rem;font-weight:700;color:#e5c07b;">${a.riot_id} · ${modalRank}</span>
          <span class="role-tag" style="font-size:0.72rem;padding:2px 8px;">MAIN ${paMainRole}</span>
          ${paSecBadge}
        </div>
        <div class="muted" style="margin-top:3px;">${modalRecord} · ${cleanQueue}</div>
        <div style="margin-top:4px;font-size:0.86rem;">
          Prom: <span class="k-num">${a.avg_kills}</span> / <span class="d-num">${a.avg_deaths}</span> / <span class="a-num">${a.avg_assists}</span>
          ${promMidHtml}
        </div>
        <div style="margin-top:6px;font-size:0.86rem;color:#d5d7de;">${d.summary}</div>
      </div>
    </div>
  `;
  const styleBox = document.getElementById('pa-style-box');
  if (styleBox && d.player_style) {
    styleBox.classList.remove('hidden');
    document.getElementById('pa-style-archetype').textContent = d.player_style.archetype || '';
    document.getElementById('pa-style-traits').innerHTML = (d.player_style.traits || [])
      .map(t => {
        const tl = String(t).toLowerCase();
        const cls = (tl.includes('alta') || tl.includes('élite') || tl.includes('bueno'))
          ? 'ptag ptag-good'
          : (tl.includes('baja') || tl.includes('bajo') ? 'ptag ptag-bad' : 'ptag ptag-warn');
        return `<span class="${cls}">${t}</span>`;
      }).join('');
    const paNoteEl = document.getElementById('pa-style-note');
    if (d.player_style.current_style && d.player_style.what_to_improve) {
      paNoteEl.innerHTML = `<div class="style-split-row"><span class="style-tag-cur">Tu estilo actual:</span> ${d.player_style.current_style}</div><div class="style-split-row"><span class="style-tag-imp">Qué mejorar:</span> ${d.player_style.what_to_improve}</div>`;
    } else {
      paNoteEl.textContent = d.player_style.tactical_note || '';
    }
  } else if (styleBox) {
    styleBox.classList.add('hidden');
  }
  setList('pa-errors', d.errors || []);
  document.getElementById('pa-pool-plan').textContent = d.pool_plan || '';
  setList('pa-goals', d.goals || []);
  const tbody = document.getElementById('pa-champs-body');
  tbody.innerHTML = (a.champions || []).map(c => {
    const tag = c.tier === 'hot' ? '🔥 ' : (c.tier === 'cold' ? '⚠️ ' : '');
    const cIcon = c.icon ? `<img class="champ-icon-xs" src="${c.icon}" alt="${c.champ}" />` : '';
    const wrCls = c.wr_pct >= 55 ? 'k-num' : (c.wr_pct <= 45 ? 'd-num' : '');
    const dVal = Number(c.avg_deaths || 0);
    const dCls = dVal <= 4.5 ? 'k-num' : (dVal >= 6.5 ? 'd-num' : 'text-warn');
    const rLbl = c.role ? formatRoleLabel(c.role) : '';
    const rBadge = rLbl
      ? `<span class="pill pill-subtle" style="font-size:0.68rem;padding:1px 6px;margin-left:5px;">${rLbl}</span>`
      : '';
    const farmOrVis = rLbl === 'SUP'
      ? `${c.avg_vision !== undefined ? c.avg_vision : '--'} vis`
      : `${c.avg_cs} CS/m`;
    return `<tr>
      <td><span class="pa-champ-nowrap">${cIcon}<strong>${tag}${c.champ}</strong>${rBadge}</span></td>
      <td class="num-col pa-tnum">${c.wins}V ${c.losses}D (${c.games})</td>
      <td class="num-col pa-tnum ${wrCls}">${c.wr_pct}%</td>
      <td class="num-col pa-tnum">${c.kda}</td>
      <td class="num-col pa-tnum ${dCls}">${c.avg_deaths}</td>
      <td class="num-col pa-tnum pa-nowrap">${farmOrVis}</td>
    </tr>`;
  }).join('');
}

let _profileRefreshRunning = false;

async function refreshProfileInline() {
  if (_profileRefreshRunning) return;
  _profileRefreshRunning = true;
  if (activeMainTab !== 'perfil') {
    activeMainTab = 'perfil';
  }
  const btn = document.getElementById('btn-topbar-analyze');
  const txt = document.getElementById('btn-topbar-analyze-txt');
  const atEl = document.getElementById('dash-analyzed-at');
  const q = (selectedDashQueue === 'flex') ? 'flex' : 'solo';

  if (btn) btn.disabled = true;
  if (txt) txt.textContent = '🔄 Analizando...';
  if (atEl) {
    atEl.textContent = `🔄 Analizando ${q === 'flex' ? 'Flexible' : 'Solo/Dúo'}...`;
    atEl.style.color = 'var(--accent-text)';
  }
  try {
    const res = await fetch('/api/analyze-profile', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ queue: q }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      const errMsg = data.error || `Error HTTP ${res.status}`;
      if (txt) txt.textContent = '⚠️ Error al analizar';
      if (atEl) {
        atEl.textContent = `⚠️ ${errMsg}`;
        atEl.style.color = '#fca5a5';
      }
      setTimeout(() => { if (txt) txt.textContent = 'Analizar perfil'; }, 2800);
      return;
    }
    if (data.partial_preserved && data.warning) {
      if (txt) txt.textContent = '⚠️ Datos parciales';
      if (atEl) {
        atEl.textContent = `⚠️ ${data.warning}`;
        atEl.style.color = '#e5c07b';
      }
    } else {
      if (txt) txt.textContent = '✅ Perfil actualizado';
      if (atEl) {
        atEl.textContent = `✅ Actualizado (${data.analysis?.analyzed_at || 'ahora'})`;
        atEl.style.color = '#6ee7b7';
      }
    }
    _lastIdleDashSig = '';
    fetchState();
    setTimeout(() => {
      if (txt) txt.textContent = 'Analizar perfil';
      if (atEl) atEl.style.color = '';
    }, 2600);
  } catch (e) {
    if (txt) txt.textContent = '⚠️ Sin conexión';
    if (atEl) {
      atEl.textContent = '⚠️ Error de conexión local.';
      atEl.style.color = '#fca5a5';
    }
    setTimeout(() => { if (txt) txt.textContent = 'Analizar perfil'; }, 2600);
  } finally {
    if (btn) btn.disabled = false;
    _profileRefreshRunning = false;
  }
}

async function openProfileAnalysisModal() {
  document.getElementById('modal-profile-analysis').classList.remove('hidden');
  syncBodyModalLock();
  const statusEl = document.getElementById('pa-status');
  const q = (selectedDashQueue === 'flex') ? 'flex' : 'solo';
  try {
    const res = await fetch(`/api/analyze-profile?queue=${encodeURIComponent(q)}`);
    const data = await res.json();
    if (data.ok && data.analysis) {
      statusEl.textContent = `Último análisis (${q === 'flex' ? 'Flexible' : 'Solo/Dúo'}): ${data.analysis.analyzed_at || 'reciente'} · ${data.analysis.games_analyzed || 0} partidas.`;
      renderProfileAnalysis(data.analysis);
    } else {
      statusEl.textContent = 'Haz clic en "Analizar ahora" para leer tus últimas 20 partidas y entrenar el coach.';
    }
  } catch (e) {}
}

async function runProfileAnalysis() {
  const statusEl = document.getElementById('pa-status');
  const btn = document.getElementById('btn-run-analysis');
  const q = (selectedDashQueue === 'flex') ? 'flex' : 'solo';
  if (btn) btn.disabled = true;
  statusEl.textContent = `Analizando tus últimas 20 partidas (${q === 'flex' ? 'Flexible' : 'Solo/Dúo'}) y generando diagnóstico...`;
  try {
    const res = await fetch('/api/analyze-profile', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ queue: q }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      statusEl.textContent = `❌ ${data.error || 'No se pudo analizar el perfil.'}`;
      return;
    }
    statusEl.textContent = `✅ Análisis completado (${data.analysis.analyzed_at}) · ${data.analysis.games_analyzed || 0} partidas guardadas.`;
    renderProfileAnalysis(data.analysis);
    fetchState();
  } catch (e) {
    statusEl.textContent = '❌ Error de conexión local.';
  } finally {
    if (btn) btn.disabled = false;
  }
}

let _fbImageBlob = null;
let _fbImageMime = 'image/webp';
let _fbImageName = 'feedback.webp';
let _fbPreviewUrl = null;
let _cachedAppVersion = '1.0.12';

function clearFeedbackImage() {
  _fbImageBlob = null;
  _fbImageMime = 'image/webp';
  _fbImageName = 'feedback.webp';
  if (_fbPreviewUrl) {
    URL.revokeObjectURL(_fbPreviewUrl);
    _fbPreviewUrl = null;
  }
  const wrap = document.getElementById('fb-image-preview-wrap');
  const img = document.getElementById('fb-image-preview');
  const meta = document.getElementById('fb-image-meta');
  const inp = document.getElementById('fb-image-input');
  if (wrap) wrap.classList.add('hidden');
  if (img) img.src = '';
  if (meta) meta.textContent = '';
  if (inp) inp.value = '';
}

async function compressFeedbackImage(file) {
  const allowed = ['image/png', 'image/jpeg', 'image/webp'];
  if (!file || !file.type || !file.type.startsWith('image/')) {
    throw new Error('Selecciona o pega una imagen válida (PNG, JPG o WebP).');
  }
  if (!allowed.includes(file.type.toLowerCase()) && !file.type.startsWith('image/')) {
    throw new Error('Formato no soportado. Usa PNG, JPG o WebP.');
  }
  const objUrl = URL.createObjectURL(file);
  try {
    const img = await new Promise((resolve, reject) => {
      const el = new Image();
      el.onload = () => resolve(el);
      el.onerror = () => reject(new Error('No se pudo leer la imagen.'));
      el.src = objUrl;
    });
    const maxW = 1600;
    let w = img.naturalWidth || img.width || 1;
    let h = img.naturalHeight || img.height || 1;
    if (w > maxW) {
      h = Math.max(1, Math.round((h * maxW) / w));
      w = maxW;
    }
    const canvas = document.createElement('canvas');
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext('2d');
    ctx.drawImage(img, 0, 0, w, h);

    const toBlob = (mime, quality) => new Promise(res => canvas.toBlob(b => res(b), mime, quality));
    let outMime = 'image/webp';
    let blob = await toBlob('image/webp', 0.82);
    if (!blob || blob.type !== 'image/webp') {
      outMime = 'image/jpeg';
      blob = await toBlob('image/jpeg', 0.82);
    }
    if (blob && blob.size > 3 * 1024 * 1024) {
      blob = await toBlob(outMime, 0.65);
    }
    if (!blob) throw new Error('No se pudo comprimir la captura.');
    if (blob.size > 3 * 1024 * 1024) {
      throw new Error('La imagen comprimida sigue superando el límite de 3 MB.');
    }
    const ext = outMime === 'image/webp' ? 'webp' : 'jpg';
    return { blob, mime: outMime, name: `feedback.${ext}`, width: w, height: h };
  } finally {
    URL.revokeObjectURL(objUrl);
  }
}

async function handleFeedbackImageFile(file) {
  const statusEl = document.getElementById('fb-status');
  try {
    if (statusEl) statusEl.textContent = 'Optimizando captura...';
    const res = await compressFeedbackImage(file);
    clearFeedbackImage();
    _fbImageBlob = res.blob;
    _fbImageMime = res.mime;
    _fbImageName = res.name;
    _fbPreviewUrl = URL.createObjectURL(res.blob);
    const wrap = document.getElementById('fb-image-preview-wrap');
    const img = document.getElementById('fb-image-preview');
    const meta = document.getElementById('fb-image-meta');
    if (img) img.src = _fbPreviewUrl;
    if (meta) {
      const kb = Math.max(1, Math.round(res.blob.size / 1024));
      meta.textContent = `${res.width}×${res.height} · ${kb} KB (${res.mime.replace('image/', '').toUpperCase()})`;
    }
    if (wrap) wrap.classList.remove('hidden');
    if (statusEl) statusEl.textContent = '';
  } catch (err) {
    if (statusEl) statusEl.textContent = `⚠️ ${err.message || 'No se pudo cargar la captura.'}`;
  }
}

function onFeedbackFileSelected(ev) {
  const f = ev && ev.target && ev.target.files && ev.target.files[0];
  if (f) handleFeedbackImageFile(f);
}

document.addEventListener('paste', (ev) => {
  const modal = document.getElementById('modal-feedback');
  if (!modal || modal.classList.contains('hidden')) return;
  const items = (ev.clipboardData && ev.clipboardData.items) || [];
  for (const item of items) {
    if (item.type && item.type.startsWith('image/')) {
      const f = item.getAsFile();
      if (f) {
        ev.preventDefault();
        handleFeedbackImageFile(f);
        break;
      }
    }
  }
});

function openFeedbackModal() {
  document.getElementById('fb-status').textContent = '';
  document.getElementById('fb-comment').value = '';
  clearFeedbackImage();
  document.getElementById('modal-feedback').classList.remove('hidden');
  syncBodyModalLock();
}

function selectFlashKey(key) {
  const k = key === 'D' ? 'D' : 'F';
  const hidden = document.getElementById('pref-flash-key');
  if (hidden) hidden.value = k;
  const pD = document.getElementById('flash-pill-D');
  const pF = document.getElementById('flash-pill-F');
  if (pD) pD.classList.toggle('active', k === 'D');
  if (pF) pF.classList.toggle('active', k === 'F');
}

async function resetAccountDataClean() {
  const okConfirm = window.confirm(
    '¿Limpiar el historial y caché local de tu cuenta activa y volver a descargar tus partidas reales de cero desde el servidor?\n\n(Tus preferencias y notas personales se conservarán intactas.)'
  );
  if (!okConfirm) return;
  const btn = document.getElementById('btn-reset-account-data');
  const st = document.getElementById('set-reset-status');
  if (btn) { btn.disabled = true; btn.textContent = '⏳ Limpiando...'; }
  if (st) {
    st.classList.remove('hidden');
    st.style.color = 'var(--accent-text)';
    st.textContent = '⏳ Limpiando archivos locales y descargando tu historial fresco desde Riot API...';
  }
  try {
    const res = await fetch('/api/reset-account-data', { method: 'POST' });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      if (st) {
        st.style.color = '#fca5a5';
        st.textContent = `⚠️ ${data.error || 'No se pudo re-sincronizar.'}`;
      }
      return;
    }
    if (st) {
      st.style.color = '#6ee7b7';
      st.textContent = `✅ ${data.message || 'Datos re-sincronizados de cero.'}`;
    }
    _lastIdleDashSig = '';
    _lastBlockSig = '';
    fetchState();
  } catch (e) {
    if (st) {
      st.style.color = '#fca5a5';
      st.textContent = '⚠️ Error de conexión local al re-sincronizar.';
    }
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '🧹 Re-sincronizar'; }
  }
}

const VALID_THEMES = ['classic', 'obsidian'];
let _savedThemeBeforeModal = document.documentElement.dataset.theme || 'classic';

function selectTheme(themeId) {
  const t = VALID_THEMES.includes(String(themeId || '').toLowerCase()) ? String(themeId).toLowerCase() : 'classic';
  document.documentElement.dataset.theme = t;
  const inp = document.getElementById('pref-theme');
  if (inp) inp.value = t;
  document.querySelectorAll('.theme-card-btn[data-theme-opt]').forEach(btn => {
    btn.classList.toggle('active', btn.getAttribute('data-theme-opt') === t);
  });
}

async function openSettingsModal() {
  document.getElementById('set-status').textContent = '';
  try {
    const res = await fetch('/api/settings');
    const s = await res.json();
    document.getElementById('set-account').value = s.account_name || '';
    document.getElementById('set-region').value = s.account_region || 'LAS';
    document.getElementById('set-pool').value = s.main_pool || '';
    document.getElementById('set-gemini').value = '';
    document.getElementById('set-gemini').placeholder = s.gemini_configured
      ? 'Clave Gemini activa (deja vacío para mantenerla)'
      : 'Pega tu clave de Google AI Studio';
    const riotEl = document.getElementById('set-riot-api');
    if (riotEl) {
      riotEl.value = '';
      riotEl.placeholder = s.riot_api_configured
        ? 'Clave Riot API activa (deja vacío para mantenerla)'
        : 'RGAPI-... (developer.riotgames.com)';
    }
    document.getElementById('set-github').value = s.github_repo || '';
    document.getElementById('set-discord').value = '';
    document.getElementById('set-discord').placeholder = s.discord_configured
      ? 'Webhook ya configurado (deja vacío para mantenerlo)'
      : 'https://discord.com/api/webhooks/...';
    const p = s.preferences || {};
    document.getElementById('pref-micro-challenge').checked = p.micro_challenge !== false;
    document.getElementById('pref-anti-tilt').checked = p.anti_tilt !== false;
    const aoEl = document.getElementById('pref-auto-open-cs');
    if (aoEl) aoEl.checked = p.auto_open_champ_select !== false;
    const aaLock = document.getElementById('pref-auto-apply-on-lock');
    if (aaLock) aaLock.checked = Boolean(p.auto_apply_on_lock);
    const aaRunes = document.getElementById('pref-auto-apply-runes');
    if (aaRunes) aaRunes.checked = p.auto_apply_runes !== false;
    const aaSpells = document.getElementById('pref-auto-apply-spells');
    if (aaSpells) aaSpells.checked = p.auto_apply_spells !== false;
    const aaItems = document.getElementById('pref-auto-apply-itemset');
    if (aaItems) aaItems.checked = p.auto_apply_itemset !== false;
    const swRow = document.getElementById('row-start-windows');
    const swEl = document.getElementById('pref-start-windows');
    if (swEl) swEl.checked = Boolean(p.start_with_windows);
    const adEl = document.getElementById('pref-anonymous-diagnostics');
    if (adEl) adEl.checked = p.anonymous_diagnostics !== false;
    if (swRow) swRow.classList.toggle('hidden', !Boolean(s.is_frozen));
    const cmpEl = document.getElementById('pref-compact-mode');
    if (cmpEl) cmpEl.checked = document.body.classList.contains('compact-mode');
    selectFlashKey((p.flash_key === 'D') ? 'D' : 'F');
    _savedThemeBeforeModal = VALID_THEMES.includes(p.theme) ? p.theme : 'classic';
    selectTheme(_savedThemeBeforeModal);
    const verEl = document.getElementById('set-app-version');
    if (s.app_version) _cachedAppVersion = s.app_version;
    if (verEl) verEl.textContent = `v${s.app_version || _cachedAppVersion}`;
    const verState = document.getElementById('set-version-state');
    if (verState) {
      if (_latestUpdateInfo && _latestUpdateInfo.update_available && _latestUpdateInfo.latest_version) {
        verState.textContent = `v${_latestUpdateInfo.latest_version} disponible`;
        verState.style.color = '#fde047';
      } else {
        verState.textContent = 'Estás al día';
        verState.style.color = '';
      }
    }
    const upSt = document.getElementById('set-update-status');
    if (upSt) {
      upSt.textContent = '';
      upSt.classList.add('hidden');
    }
  } catch (e) {}
  document.getElementById('modal-settings').classList.remove('hidden');
  syncBodyModalLock();
}

function closeModal(id, saved = false) {
  const el = document.getElementById(id);
  if (el) el.classList.add('hidden');
  if (id === 'modal-settings' && !saved) {
    selectTheme(_savedThemeBeforeModal);
  }
  syncBodyModalLock();
}

function closeModalBackdrop(ev, id) {
  if (ev.target && ev.target.id === id) closeModal(id);
}

async function submitFeedback() {
  const category = document.getElementById('fb-category').value;
  const comment = document.getElementById('fb-comment').value.trim();
  const statusEl = document.getElementById('fb-status');
  const btn = document.getElementById('btn-submit-feedback');
  if (!comment) {
    statusEl.textContent = 'Escribe un comentario corto primero.';
    return;
  }
  if (btn) btn.disabled = true;
  statusEl.textContent = _fbImageBlob ? 'Enviando reporte con captura...' : 'Enviando...';
  try {
    const fd = new FormData();
    fd.append('category', category);
    fd.append('comment', comment);
    fd.append('app_version', _cachedAppVersion || '1.0.3');
    if (_fbImageBlob) {
      fd.append('screenshot', _fbImageBlob, _fbImageName);
    }
    const res = await fetch('/api/feedback', {
      method: 'POST',
      body: fd,
    });
    const data = await res.json();
    if (!res.ok) {
      statusEl.textContent = `⚠️ ${data.error || 'Error al enviar el reporte.'}`;
      statusEl.style.color = '#fca5a5';
      return;
    }
    if (data.discord_sent) {
      statusEl.textContent = '✅ ¡Gracias! Tu feedback fue enviado correctamente.';
      statusEl.style.color = '#6ee7b7';
      clearFeedbackImage();
      setTimeout(() => closeModal('modal-feedback'), 1800);
    } else {
      statusEl.textContent = '⚠️ No pudimos enviar tu feedback en este momento. Intenta nuevamente más tarde.';
      statusEl.style.color = '#fde047';
    }
  } catch (e) {
    statusEl.textContent = '⚠️ Error de conexión local al enviar el reporte.';
    statusEl.style.color = '#fca5a5';
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function saveSettings() {
  const statusEl = document.getElementById('set-status');
  const payload = {
    account_name: document.getElementById('set-account').value.trim(),
    account_region: document.getElementById('set-region').value.trim(),
    main_pool: document.getElementById('set-pool').value.trim(),
    github_repo: document.getElementById('set-github').value.trim(),
    preferences: {
      micro_challenge: document.getElementById('pref-micro-challenge').checked,
      anti_tilt: document.getElementById('pref-anti-tilt').checked,
      auto_open_champ_select: document.getElementById('pref-auto-open-cs') ? document.getElementById('pref-auto-open-cs').checked : true,
      auto_apply_on_lock: document.getElementById('pref-auto-apply-on-lock') ? document.getElementById('pref-auto-apply-on-lock').checked : false,
      auto_apply_runes: document.getElementById('pref-auto-apply-runes') ? document.getElementById('pref-auto-apply-runes').checked : true,
      auto_apply_spells: document.getElementById('pref-auto-apply-spells') ? document.getElementById('pref-auto-apply-spells').checked : true,
      auto_apply_itemset: document.getElementById('pref-auto-apply-itemset') ? document.getElementById('pref-auto-apply-itemset').checked : true,
      start_with_windows: document.getElementById('pref-start-windows') ? document.getElementById('pref-start-windows').checked : false,
      anonymous_diagnostics: document.getElementById('pref-anonymous-diagnostics') ? document.getElementById('pref-anonymous-diagnostics').checked : true,
      flash_key: document.getElementById('pref-flash-key') ? document.getElementById('pref-flash-key').value : 'F',
      theme: document.getElementById('pref-theme') ? document.getElementById('pref-theme').value : 'classic',
    },
  };
  const gem = document.getElementById('set-gemini').value.trim();
  if (gem) payload.gemini_api_key = gem;
  const riotKey = document.getElementById('set-riot-api') ? document.getElementById('set-riot-api').value.trim() : '';
  if (riotKey) payload.riot_api_key = riotKey;
  const disc = document.getElementById('set-discord').value.trim();
  if (disc) payload.discord_webhook_url = disc;

  statusEl.textContent = 'Guardando...';
  try {
    const res = await fetch('/api/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (data.ok) {
      document.getElementById('brand-account').textContent = data.account_name;
      document.getElementById('brand-region').textContent = data.account_region;
      if (data.preferences && data.preferences.theme) {
        _savedThemeBeforeModal = data.preferences.theme;
        selectTheme(_savedThemeBeforeModal);
      }
      _lastIdleDashSig = '';
      _lastBlockSig = '';
      fetchState();
      statusEl.textContent = '✅ Perfil guardado correctamente.';
      setTimeout(() => closeModal('modal-settings', true), 1200);
    }
  } catch (e) {
    statusEl.textContent = 'Error al guardar.';
  }
}

async function shutdownCoach() {
  if (!confirm('¿Apagar el servidor de LoL Coach?')) return;
  try {
    await fetch('/api/shutdown', { method: 'POST' });
    const pill = document.getElementById('phase-pill');
    if (pill) {
      pill.textContent = 'Apagado';
      pill.className = 'pill pill-idle';
    }
    alert('LoL Coach se apagó correctamente. Ya puedes cerrar esta pestaña.');
  } catch (e) {}
}

initVoiceSelector();
initCompactMode();
function selectRuneVariant(variantId) {
  selectedRuneVariant = variantId === 'alt' ? 'alt' : 'standard';
  renderRuneVariantBarAndBoard(null);
}

let _csDraftForceOpen = false;

function toggleCsDraftCard() {
  _csDraftForceOpen = !_csDraftForceOpen;
  const cpCard = document.getElementById('cs-counterpick-card');
  const btn = document.getElementById('btn-cs-expand-draft');
  if (cpCard) cpCard.classList.toggle('hidden', !_csDraftForceOpen);
  if (btn) {
    btn.setAttribute('aria-expanded', _csDraftForceOpen ? 'true' : 'false');
    btn.textContent = _csDraftForceOpen ? '▴ Ocultar Draft' : '▾ Ver Draft';
  }
}

function renderRuneVariantBarAndBoard(fallbackMatrix, synergyNote = '') {
  const swEl = document.getElementById('rune-variant-switcher');
  const subEl = document.getElementById('rune-variant-sub');
  const boardEl = document.getElementById('rune-matrix-wrap');
  const variants = _latestRuneVariants || [];
  const activeVar = variants.find(v => v.id === selectedRuneVariant) || variants[0] || null;

  if (swEl && variants.length >= 2) {
    swEl.classList.remove('hidden');
    swEl.innerHTML = variants.map(v =>
      `<button type="button" class="rvar-pill ${v.id === (activeVar && activeVar.id) ? 'active' : ''}" onclick="selectRuneVariant('${v.id}')">${v.label}</button>`
    ).join('');
  } else if (swEl) {
    swEl.classList.add('hidden');
  }

  const subText = (selectedRuneVariant === 'standard' && synergyNote)
    ? synergyNote
    : ((activeVar && activeVar.subtitle) ? activeVar.subtitle : synergyNote);
  if (subEl && subText) {
    subEl.classList.remove('hidden');
    subEl.textContent = subText;
  } else if (subEl) {
    subEl.classList.add('hidden');
  }

  const rm = (activeVar && activeVar.rune_matrix) ? activeVar.rune_matrix : fallbackMatrix;
  if (boardEl && rm && rm.primary && rm.secondary) {
    const renderTreeCol = (tree, isSec) => {
      const head = `<div class="rb-head">${tree.icon ? `<img src="${tree.icon}" alt="${tree.name}" />` : ''}<span>${tree.name}</span></div>`;
      const activeNames = [];
      const rowsHtml = (tree.rows || []).map((row, rIdx) => {
        const isKey = (!isSec && rIdx === 0);
        const nodes = row.map(n => {
          if (n.active) activeNames.push(n.name);
          const cls = `rb-node ${isKey ? 'key' : ''} ${n.active ? (isSec ? 'active sec' : 'active') : 'dim'}`;
          return `<div class="${cls}" data-rune-name="${String(n.name || '').replace(/"/g, '&quot;')}">${n.icon ? `<img src="${n.icon}" alt="${n.name}" loading="lazy" />` : ''}</div>`;
        }).join('');
        return `<div class="rb-row">${nodes}</div>`;
      }).join('');
      return `<div class="rb-col">${head}${rowsHtml}<div class="rb-summary">${activeNames.join(' · ')}</div></div>`;
    };
    const shardNames = [];
    const shardRowsHtml = (rm.shards || []).map(row => {
      const nodes = row.map(n => {
        if (n.active) shardNames.push(n.name);
        const cls = `rb-node shard ${n.active ? 'active' : 'dim'}`;
        return `<div class="${cls}" data-rune-name="${String(n.name || '').replace(/"/g, '&quot;')}">${n.icon ? `<img src="${n.icon}" alt="${n.name}" loading="lazy" />` : ''}</div>`;
      }).join('');
      return `<div class="rb-row">${nodes}</div>`;
    }).join('');
    const shardsCol = `<div class="rb-col"><div class="rb-head"><span>Fragmentos</span></div>${shardRowsHtml}<div class="rb-summary">${shardNames.join(' · ')}</div></div>`;
    boardEl.innerHTML = `${renderTreeCol(rm.primary, false)}${renderTreeCol(rm.secondary, true)}${shardsCol}`;
  }
}

let activeMainTab = 'perfil';
let _lastKnownPhase = 'IDLE';

function selectMainTab(tab) {
  const valid = ['perfil', 'champ', 'live', 'history'];
  activeMainTab = valid.includes(tab) ? tab : 'perfil';
  fetchState();
}

function setMobileHomeTab(tab) {
  const valid = ['perfil', 'micromacro'];
  const t = valid.includes(tab) ? tab : 'perfil';
  document.body.classList.remove('mob-tab-perfil', 'mob-tab-micromacro', 'mob-tab-historial');
  document.body.classList.add(`mob-tab-${t}`);
  valid.forEach(k => {
    const b = document.getElementById(`mtab-${k}`);
    if (b) b.classList.toggle('active', k === t);
  });
}

let _latestUpdateInfo = null;
let _updateBannerDismissed = false;

let _updateInProgress = false;

function handleTopbarUpdateClick() {
  if (_updateInProgress || !_latestUpdateInfo || !_latestUpdateInfo.update_available) return;
  if (_latestUpdateInfo.can_auto_update && _latestUpdateInfo.download_url) {
    _updateBannerDismissed = false;
    renderUpdateBanner(_latestUpdateInfo);
    applyAppUpdate();
  } else {
    window.open(_latestUpdateInfo.release_url || 'https://github.com/Nahoi66/lol-coach/releases/latest', '_blank', 'noopener');
  }
}

function renderUpdateBanner(info) {
  const banner = document.getElementById('update-banner');
  const textEl = document.getElementById('update-banner-text');
  const applyBtn = document.getElementById('btn-apply-update');
  const ghBtn = document.getElementById('btn-github-update');
  const topBtn = document.getElementById('btn-topbar-update');
  const setDot = document.getElementById('settings-update-dot');
  const verState = document.getElementById('set-version-state');
  const hasUpdate = Boolean(info && info.update_available);

  // Evitar duplicar botones: mostrar el botón dorado superior solo cuando el banner está cerrado (y no hay descarga en curso)
  if (topBtn) {
    const showTopBtn = hasUpdate && _updateBannerDismissed && !_updateInProgress;
    topBtn.classList.toggle('hidden', !showTopBtn);
    if (showTopBtn) {
      const lv = info.latest_version ? `v${info.latest_version}` : '';
      topBtn.innerHTML = `<span>⚡ Actualizar${lv ? ' ' + lv : ''}</span>`;
    }
  }
  if (setDot) setDot.classList.toggle('hidden', !hasUpdate || _updateInProgress);
  if (verState) {
    if (hasUpdate && info.latest_version) {
      verState.textContent = `v${info.latest_version} disponible`;
      verState.style.color = '#fde047';
    } else {
      verState.textContent = 'Estás al día';
      verState.style.color = '';
    }
  }

  if (!banner || !textEl) return;
  if (!hasUpdate || _updateBannerDismissed) {
    banner.classList.add('hidden');
    return;
  }
  if (!_updateInProgress) {
    const latestVer = info.latest_version ? `v${info.latest_version}` : 'nueva versión';
    textEl.textContent = `✨ Nueva versión ${latestVer} disponible`;
    if (applyBtn) {
      const canAuto = Boolean(info.can_auto_update && info.download_url);
      applyBtn.classList.toggle('hidden', !canAuto);
      applyBtn.disabled = false;
    }
    if (ghBtn) {
      ghBtn.href = info.release_url || 'https://github.com/Nahoi66/lol-coach/releases/latest';
      const canAuto = Boolean(info.can_auto_update && info.download_url);
      ghBtn.classList.toggle('hidden', canAuto);
    }
  }
  banner.classList.remove('hidden');
}

function dismissUpdateBanner() {
  _updateBannerDismissed = true;
  renderUpdateBanner(_latestUpdateInfo);
}

async function checkAppUpdates(force = false) {
  const statusEl = document.getElementById('set-update-status');
  const btn = document.getElementById('btn-check-updates');
  if (force) {
    _updateBannerDismissed = false;
    if (btn) btn.disabled = true;
    if (statusEl) {
      statusEl.textContent = '⏳ Buscando actualizaciones en GitHub...';
      statusEl.style.color = 'var(--accent-text)';
      statusEl.classList.remove('hidden');
    }
  }
  try {
    const url = force ? '/api/update-check?force=1' : '/api/update-check';
    const res = await fetch(url);
    const data = await res.json().catch(() => ({}));
    if (data && data.ok) {
      if (data.current_version) _cachedAppVersion = data.current_version;
      _latestUpdateInfo = data;
      renderUpdateBanner(data);
      if (force && statusEl) {
        if (data.update_available) {
          const v = data.latest_version ? `v${data.latest_version}` : 'nueva versión';
          statusEl.textContent = data.can_auto_update
            ? `✨ Nueva versión ${v} disponible. Usa "⚡ Actualizar ahora" arriba.`
            : `✨ Nueva versión ${v} disponible en GitHub Releases.`;
          statusEl.style.color = '#fde047';
          statusEl.classList.remove('hidden');
        } else {
          const verState = document.getElementById('set-version-state');
          if (verState) {
            verState.textContent = 'Estás al día';
            verState.style.color = '#6ee7b7';
          }
          statusEl.textContent = '';
          statusEl.classList.add('hidden');
        }
      }
    } else if (force && statusEl) {
      statusEl.textContent = `⚠️ ${data.error || 'No se pudo consultar actualizaciones.'}`;
      statusEl.style.color = '#fca5a5';
    }
  } catch (e) {
    if (force && statusEl) {
      statusEl.textContent = '⚠️ Error de red al buscar actualizaciones.';
      statusEl.style.color = '#fca5a5';
    }
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function applyAppUpdate() {
  if (_updateInProgress || !_latestUpdateInfo || !_latestUpdateInfo.download_url) return;
  _updateInProgress = true;
  const prevVersion = _cachedAppVersion;
  const relUrl = _latestUpdateInfo.release_url || 'https://github.com/Nahoi66/lol-coach/releases/latest';
  const textEl = document.getElementById('update-banner-text');
  const applyBtn = document.getElementById('btn-apply-update');
  const ghBtn = document.getElementById('btn-github-update');
  const topBtn = document.getElementById('btn-topbar-update');
  if (applyBtn) { applyBtn.disabled = true; applyBtn.classList.add('hidden'); }
  if (topBtn) { topBtn.disabled = true; topBtn.classList.add('hidden'); }
  if (ghBtn) ghBtn.classList.add('hidden');
  if (textEl) {
    textEl.textContent = '⬇️ Descargando actualización... EloForge se reiniciará solo en unos segundos.';
  }
  try {
    const res = await fetch('/api/apply-update', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ download_url: _latestUpdateInfo.download_url }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      _updateInProgress = false;
      if (textEl) textEl.textContent = `❌ ${data.error || 'No se pudo aplicar la actualización.'}`;
      if (applyBtn) { applyBtn.disabled = false; applyBtn.classList.remove('hidden'); }
      return;
    }
    if (textEl) {
      textEl.textContent = '✅ Actualización descargada. Reiniciando EloForge automáticamente...';
    }
    let sawDown = false;
    let tries = 0;
    const pollReload = setInterval(async () => {
      tries += 1;
      if (tries > 20) {
        clearInterval(pollReload);
        _updateInProgress = false;
        if (textEl) {
          textEl.textContent = '⚠️ El reinicio automático tardó demasiado. Descarga la última versión manualmente:';
        }
        if (ghBtn) {
          ghBtn.href = relUrl;
          ghBtn.classList.remove('hidden');
        }
        return;
      }
      try {
        const ping = await fetch('/api/settings', { cache: 'no-store' });
        if (ping.ok) {
          const pj = await ping.json().catch(() => ({}));
          if (sawDown || (pj.app_version && pj.app_version !== prevVersion)) {
            clearInterval(pollReload);
            window.location.reload();
          }
        }
      } catch (err) {
        sawDown = true;
      }
    }, 1500);
  } catch (e) {
    _updateInProgress = false;
    if (textEl) textEl.textContent = '❌ Error de conexión al descargar la actualización.';
    if (applyBtn) { applyBtn.disabled = false; applyBtn.classList.remove('hidden'); }
  }
}

// ─── Tooltip flotante Hextech global (#ef-tooltip) ────────────────────────────
window._efTooltipsMeta = null;

async function _loadTooltipsMeta() {
  if (window._efTooltipsMeta) return window._efTooltipsMeta;
  try {
    const r = await fetch('/api/tooltips-meta');
    if (r.ok) {
      window._efTooltipsMeta = await r.json();
    }
  } catch (e) {}
  return window._efTooltipsMeta;
}

const _EF_METRIC_TIPS = {
  'forge': { t: 'Escala FORGE (/100)', d: 'Nota EloForge (/100) basada en impacto de la partida (independiente de la calificación de maestría del cliente de LoL).' },
  'cs@10': { t: 'CS@10 (Minuto 10)', d: 'Promedio de súbditos (o campamentos) acumulados al minuto 10. Clave para medir tu fase de líneas.' },
  'gd@15': { t: 'GD@15 (Ventaja de Oro)', d: 'Diferencia promedio de oro contra tu rival directo de línea al minuto 15.' },
  'daño / oro': { t: 'Conversión Daño / Oro', d: 'Cuánto daño a campeones generas por cada moneda de oro obtenida. ≥ 1.0x indica buena eficiencia.' },
  'daño/oro': { t: 'Conversión Daño / Oro', d: 'Cuánto daño a campeones generas por cada moneda de oro obtenida. ≥ 1.0x indica buena eficiencia.' },
  'dpm': { t: 'DPM (Daño por Minuto)', d: 'Daño promedio infligido a campeones enemigos por cada minuto de partida.' },
  'daño / min': { t: 'DPM (Daño por Minuto)', d: 'Daño promedio infligido a campeones enemigos por cada minuto de partida.' },
  'gpm': { t: 'GPM (Oro por Minuto)', d: 'Oro promedio ganado por minuto entre farm, placas, objetivos y asesinatos.' },
  'oro / min': { t: 'GPM (Oro por Minuto)', d: 'Oro promedio ganado por minuto entre farm, placas, objetivos y asesinatos.' },
  '% daño': { t: 'Cuota de Daño del Equipo', d: 'Porcentaje del daño total a campeones de tu equipo que aportas en promedio.' },
  '% daño equipo': { t: 'Cuota de Daño del Equipo', d: 'Porcentaje del daño total a campeones de tu equipo que aportas en promedio.' },
  '% oro': { t: 'Cuota de Oro del Equipo', d: 'Porcentaje del oro total de tu equipo que concentras en promedio.' },
  '% oro equipo': { t: 'Cuota de Oro del Equipo', d: 'Porcentaje del oro total de tu equipo que concentras en promedio.' },
  'kp%': { t: 'Kill Participation (KP%)', d: 'Porcentaje de los asesinatos de tu equipo en los que participaste (kills + asistencias).' },
  'kda': { t: 'Ratio KDA', d: 'Relación (Asesinatos + Asistencias) dividido por Muertes en tus partidas recientes del rol principal.' },
  'visión': { t: 'Visión & Pinks', d: 'Puntuación de visión total y Centinelas de Control (Pinks) comprados.' },
  'visión (sup)': { t: 'Visión (Soporte)', d: 'Puntuación promedio de visión generada por partida en Soporte (wards colocados, despejados y Pinks).' },
  'visión/p': { t: 'Visión por Partida', d: 'Puntuación promedio de visión generada por partida (wards colocados y despejados).' },
  'cs / oro': { t: 'CS / Oro Total', d: 'Súbditos/monstruos totales (y CS/min) junto al oro acumulado en la partida.' },
  'placas/p': { t: 'Placas de Torre / Partida', d: 'Placas de torre promedio derribadas antes del minuto 14.' },
  'daño torres': { t: 'Daño a Estructuras', d: 'Daño promedio infligido a torres e inhibidores para convertir peleas en mapa.' },
  'muertes 0–14m': { t: 'Muertes en Early Game', d: 'Promedio de muertes antes del minuto 14 (fase de líneas).' },
  'muertes 14m+': { t: 'Muertes en Mid/Late Game', d: 'Promedio de muertes después del minuto 14 (rotaciones y teamfights).' },
  'muertes 1v1': { t: 'Muertes en Solitario (1v1)', d: 'Promedio de veces que mueres en duelos 1v1 sin intervención del jungla.' },
};

function _resolveTooltipContent(target) {
  if (!target || target.nodeType !== 1) return null;
  const meta = window._efTooltipsMeta;

  // 1) Elemento con data-tip explícito
  const tipEl = target.closest('[data-tip]');
  if (tipEl) {
    const body = String(tipEl.getAttribute('data-tip') || '').trim();
    const title = String(tipEl.getAttribute('data-tip-title') || '').trim();
    if (body) return { title, gold: 0, body };
  }

  // 2) Ítem por data-item-id o por URL oficial de Data Dragon (/img/item/<id>.png)
  const itemEl = target.closest('[data-item-id], img.item-icon, img.sub-comp-ico, img.enemy-item-icon, img.op-item-ico');
  if (itemEl) {
    let iid = String(itemEl.getAttribute('data-item-id') || '').trim();
    if (!iid && itemEl.tagName === 'IMG') {
      const m = String(itemEl.getAttribute('src') || '').match(/\/img\/item\/(\d+)\.png/);
      if (m) iid = m[1];
    }
    if (iid && Number(iid) > 0 && meta && meta.items && meta.items[iid]) {
      const it = meta.items[iid];
      return { title: it.n, gold: it.g || 0, body: it.d || '' };
    }
    const alt = String(itemEl.getAttribute('alt') || '').trim();
    if (alt && alt !== 'item' && alt !== 'trinket') return { title: alt, gold: 0, body: '' };
  }

  // 3) Hechizo de invocador (/img/spell/<Key>.png)
  const spellImg = target.closest('img.spell-icon, img.op-mini-ico:not(.round)');
  if (spellImg) {
    const m = String(spellImg.getAttribute('src') || '').match(/\/img\/spell\/([A-Za-z0-9_]+)\.png/);
    if (m && meta && meta.spells && meta.spells[m[1]]) {
      const sp = meta.spells[m[1]];
      return { title: sp.n, gold: 0, body: sp.d || '' };
    }
  }

  // 4) Runas y fragmentos (perk-images/... en tablero 3x4 de Fase 1 y 5v5)
  const runeNode = target.closest('.rb-node');
  const runeImg = target.closest('img.rb-ico, img.op-mini-ico.round, .rb-node img') || (runeNode ? runeNode.querySelector('img') : null);
  if (runeImg || runeNode) {
    if (runeImg && meta && meta.runes) {
      const src = String(runeImg.getAttribute('src') || '');
      const idx = src.toLowerCase().indexOf('perk-images/');
      if (idx >= 0) {
        const key = src.slice(idx).toLowerCase();
        if (meta.runes[key]) return { title: meta.runes[key].n, gold: 0, body: meta.runes[key].d || '' };
      }
      const alt = String(runeImg.getAttribute('alt') || '').trim().toLowerCase();
      if (alt && meta.runes[alt]) return { title: meta.runes[alt].n, gold: 0, body: meta.runes[alt].d || '' };
    }
    const rName = String((runeNode && runeNode.getAttribute('data-rune-name')) || (runeImg && runeImg.getAttribute('alt')) || '').trim();
    if (rName) {
      const isShard = runeNode && runeNode.classList.contains('shard');
      return {
        title: rName,
        gold: 0,
        body: isShard ? 'Fragmento de estadísticas para ajustar daño, velocidad o aguante en fase de líneas.' : 'Runa oficial del árbol seleccionado.',
      };
    }
  }

  // 5) Etiquetas de métricas clave (FORGE, CS@10, GD@15, Daño/Oro, DPM, GPM, KP%, Visión, KDA)
  const metricEl = target.closest('.op-table thead th, .mm-stat-lbl, .kpi-label, .kpi-lbl, .mm-kpi-lbl');
  if (metricEl) {
    const txt = String(metricEl.textContent || '').trim().toLowerCase();
    if (_EF_METRIC_TIPS[txt]) {
      return { title: _EF_METRIC_TIPS[txt].t, gold: 0, body: _EF_METRIC_TIPS[txt].d };
    }
  }

  return null;
}

function initEloForgeTooltips() {
  const tipBox = document.getElementById('ef-tooltip');
  if (!tipBox || window._efTooltipBound) return;
  window._efTooltipBound = true;
  _loadTooltipsMeta();

  let activeTarget = null;
  let showTimer = null;
  let lastPointer = { clientX: 0, clientY: 0 };
  const HOVER_DELAY_MS = 120;

  function positionTip(ev) {
    const pad = 12;
    const vw = window.innerWidth || 1280;
    const vh = window.innerHeight || 720;
    const rect = tipBox.getBoundingClientRect();
    let x = ev.clientX + 14;
    let y = ev.clientY + 16;
    if (x + rect.width + pad > vw) x = ev.clientX - rect.width - 14;
    x = Math.max(pad, Math.min(vw - rect.width - pad, x));
    if (y + rect.height + pad > vh) y = ev.clientY - rect.height - 14;
    y = Math.max(pad, Math.min(vh - rect.height - pad, y));
    tipBox.style.left = `${Math.round(x)}px`;
    tipBox.style.top = `${Math.round(y)}px`;
  }

  function hideTip() {
    if (showTimer) { clearTimeout(showTimer); showTimer = null; }
    activeTarget = null;
    tipBox.classList.add('hidden');
  }

  function renderTip(info, ptr) {
    const goldHtml = info.gold > 0 ? `<span class="ef-tt-gold">💰 ${info.gold}g</span>` : '';
    const headHtml = info.title
      ? `<div class="ef-tt-head"><span class="ef-tt-title">${info.title}</span>${goldHtml}</div>`
      : '';
    const bodyHtml = info.body ? `<div class="ef-tt-body">${info.body}</div>` : '';
    tipBox.innerHTML = headHtml + bodyHtml;
    tipBox.classList.remove('hidden');
    positionTip(ptr);
  }

  document.addEventListener('mouseover', (ev) => {
    const info = _resolveTooltipContent(ev.target);
    if (!info || (!info.title && !info.body)) {
      hideTip();
      return;
    }
    lastPointer = { clientX: ev.clientX, clientY: ev.clientY };
    if (showTimer) { clearTimeout(showTimer); showTimer = null; }
    activeTarget = ev.target;
    showTimer = setTimeout(() => {
      showTimer = null;
      if (!activeTarget) return;
      renderTip(info, lastPointer);
    }, HOVER_DELAY_MS);
  });

  document.addEventListener('mousemove', (ev) => {
    lastPointer = { clientX: ev.clientX, clientY: ev.clientY };
    if (!activeTarget || tipBox.classList.contains('hidden')) return;
    positionTip(ev);
  });

  document.addEventListener('mouseout', (ev) => {
    if (!activeTarget) return;
    if (!ev.relatedTarget || ev.relatedTarget === document.documentElement) hideTip();
  });

  window.addEventListener('scroll', hideTip, true);
  document.addEventListener('mousedown', hideTip);
}

initEloForgeTooltips();
setMobileHomeTab('perfil');
fetchState();
setTimeout(() => checkAppUpdates(false), 1200);
setInterval(fetchState, 2000);
if (new URLSearchParams(window.location.search).get('qr') === '1') {
  setTimeout(() => openMobileQrModal(), 350);
}

// Reporte silencioso de errores JS no controlados (respeta 'Diagnósticos anónimos' en backend, cooldown 10 min)
(function initClientErrorReporting() {
  const seen = new Map();
  const COOLDOWN_MS = 10 * 60 * 1000;
  function sendJsErr(errType, msg) {
    try {
      const clean = String(msg || '').replace(/\s+/g, ' ').trim().slice(0, 220);
      if (!clean) return;
      const key = `${errType}:${clean.slice(0, 80)}`;
      const now = Date.now();
      if (seen.has(key) && (now - seen.get(key)) < COOLDOWN_MS) return;
      seen.set(key, now);
      fetch('/api/client-error', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ error_type: errType, message: clean }),
      }).catch(() => {});
    } catch (_) {}
  }
  window.addEventListener('error', (ev) => {
    const msg = ev && (ev.message || (ev.error && ev.error.message)) ? `${ev.message || ev.error.message} (${ev.lineno || 0}:${ev.colno || 0})` : '';
    sendJsErr((ev && ev.error && ev.error.name) || 'WindowError', msg);
  });
  window.addEventListener('unhandledrejection', (ev) => {
    const r = ev && ev.reason;
    const msg = (r && typeof r === 'object') ? (r.message || String(r)) : String(r || '');
    sendJsErr((r && r.name) || 'UnhandledRejection', msg);
  });
})();
