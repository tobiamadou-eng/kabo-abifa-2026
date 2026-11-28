/**
 * KABO Shared Frontend Utilities
 * Aligné sur Notes/CONTRAT_API_WS.md (V1.1)
 */
(function (global) {
  'use strict';

  function formatFCFA(amount) {
    const num = Number(amount || 0);
    return `${Math.round(num).toLocaleString('fr-FR').replace(/\u202f|\u00a0/g, ' ')} FCFA`;
  }

  function formatNumber(amount) {
    const num = Number(amount || 0);
    return Math.round(num).toLocaleString('fr-FR').replace(/\u202f|\u00a0/g, ' ');
  }

  function escapeHtml(value) {
    if (value === null || value === undefined) return '';
    return String(value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }

  function formatTime(isoStr) {
    if (!isoStr) return '—';
    try {
      const normalized = isoStr.includes('T') || isoStr.endsWith('Z') ? isoStr : isoStr.replace(' ', 'T') + 'Z';
      const d = new Date(normalized);
      if (Number.isNaN(d.getTime())) return String(isoStr);
      return d.toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    } catch (_) {
      return String(isoStr);
    }
  }

  function formatDateTime(isoStr) {
    if (!isoStr) return '—';
    try {
      const normalized = isoStr.includes('T') || isoStr.endsWith('Z') ? isoStr : isoStr.replace(' ', 'T') + 'Z';
      const d = new Date(normalized);
      if (Number.isNaN(d.getTime())) return String(isoStr);
      return d.toLocaleString('fr-FR', {
        day: '2-digit',
        month: '2-digit',
        hour: '2-digit',
        minute: '2-digit'
      });
    } catch (_) {
      return String(isoStr);
    }
  }

  async function apiFetch(url, options) {
    const opts = Object.assign({ headers: {} }, options || {});
    if (opts.body && typeof opts.body === 'object' && !(opts.body instanceof FormData)) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(opts.body);
    }

    const res = await fetch(url, opts);
    let data = null;
    const contentType = res.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      data = await res.json();
    } else {
      const txt = await res.text();
      data = { detail: txt };
    }

    if (!res.ok) {
      const msg = (data && (data.detail || data.message)) || `Erreur HTTP ${res.status}`;
      const err = new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
      err.status = res.status;
      err.payload = data;
      throw err;
    }
    return data;
  }

  function playBeep(type) {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.connect(gain);
      gain.connect(ctx.destination);

      if (type === 'success') {
        osc.type = 'sine';
        osc.frequency.setValueAtTime(660, ctx.currentTime);
        osc.frequency.setValueAtTime(990, ctx.currentTime + 0.08);
        gain.gain.setValueAtTime(0.16, ctx.currentTime);
        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.28);
        osc.start(ctx.currentTime);
        osc.stop(ctx.currentTime + 0.3);
      } else if (type === 'error') {
        osc.type = 'sawtooth';
        osc.frequency.setValueAtTime(220, ctx.currentTime);
        osc.frequency.setValueAtTime(160, ctx.currentTime + 0.12);
        gain.gain.setValueAtTime(0.18, ctx.currentTime);
        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.35);
        osc.start(ctx.currentTime);
        osc.stop(ctx.currentTime + 0.36);
      } else {
        osc.type = 'triangle';
        osc.frequency.setValueAtTime(520, ctx.currentTime);
        gain.gain.setValueAtTime(0.12, ctx.currentTime);
        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.2);
        osc.start(ctx.currentTime);
        osc.stop(ctx.currentTime + 0.22);
      }
    } catch (_) {
      // AudioContext bloqué avant interaction utilisateur : ignorer silencieusement
    }
  }

  function vibrate(pattern) {
    try {
      if (navigator && typeof navigator.vibrate === 'function') {
        navigator.vibrate(pattern);
      }
    } catch (_) {
      // Non supporté
    }
  }

  function ensureToastContainer() {
    let el = document.getElementById('kabo-toast-container');
    if (!el) {
      el = document.createElement('div');
      el.id = 'kabo-toast-container';
      el.className = 'fixed top-3 right-3 left-3 sm:left-auto sm:w-96 z-50 flex flex-col gap-2 pointer-events-none';
      document.body.appendChild(el);
    }
    return el;
  }

  function showToast(message, type) {
    const container = ensureToastContainer();
    const kind = type || 'info';
    const styles = {
      success: 'bg-green-700 text-white border-green-500',
      error: 'bg-red-700 text-white border-red-500',
      warning: 'bg-orange-600 text-white border-orange-400',
      info: 'bg-slate-900 text-white border-slate-700'
    };
    const icons = {
      success: '✅',
      error: '🚨',
      warning: '🔥',
      info: '⚡'
    };

    const toast = document.createElement('div');
    toast.className = `pointer-events-auto border rounded-xl px-4 py-3 shadow-xl text-sm font-semibold flex items-start gap-2.5 transition-all duration-300 ${styles[kind] || styles.info}`;
    toast.innerHTML = `<span class="text-base leading-none mt-0.5">${icons[kind] || '⚡'}</span><span class="flex-1 leading-snug">${escapeHtml(message)}</span>`;
    container.appendChild(toast);

    setTimeout(() => {
      toast.style.opacity = '0';
      toast.style.transform = 'translateY(-6px)';
      setTimeout(() => toast.remove(), 300);
    }, 4200);
  }

  function connectWS(role, onMessage, onStatusChange) {
    let ws = null;
    let reconnectDelay = 1000;
    let closedManually = false;

    function setStatus(state) {
      if (typeof onStatusChange === 'function') onStatusChange(state);
      const badge = document.getElementById('ws-status-badge');
      if (badge) {
        if (state === 'connected') {
          badge.className = 'inline-flex items-center gap-1.5 text-xs font-bold px-2.5 py-1 rounded-full bg-green-500/20 text-green-300 border border-green-500/40';
          badge.innerHTML = '<span class="w-2 h-2 rounded-full bg-green-400 animate-pulse"></span><span>Live</span>';
        } else if (state === 'connecting') {
          badge.className = 'inline-flex items-center gap-1.5 text-xs font-bold px-2.5 py-1 rounded-full bg-orange-500/20 text-orange-300 border border-orange-500/40';
          badge.innerHTML = '<span class="w-2 h-2 rounded-full bg-orange-400 animate-ping"></span><span>Synchro...</span>';
        } else {
          badge.className = 'inline-flex items-center gap-1.5 text-xs font-bold px-2.5 py-1 rounded-full bg-red-500/20 text-red-300 border border-red-500/40';
          badge.innerHTML = '<span class="w-2 h-2 rounded-full bg-red-400"></span><span>Hors ligne</span>';
        }
      }
    }

    function open() {
      if (closedManually) return;
      setStatus('connecting');
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const url = `${proto}//${window.location.host}/ws/live?role=${encodeURIComponent(role)}`;

      try {
        ws = new WebSocket(url);
      } catch (_) {
        scheduleReconnect();
        return;
      }

      ws.onopen = function () {
        reconnectDelay = 1000;
        setStatus('connected');
      };

      ws.onmessage = function (evt) {
        try {
          const payload = JSON.parse(evt.data);
          if (typeof onMessage === 'function') onMessage(payload);
        } catch (_) {
          // Ignorer trame non JSON
        }
      };

      ws.onclose = function () {
        setStatus('disconnected');
        if (!closedManually) scheduleReconnect();
      };

      ws.onerror = function () {
        setStatus('disconnected');
      };
    }

    function scheduleReconnect() {
      setTimeout(() => {
        reconnectDelay = Math.min(reconnectDelay * 1.5, 8000);
        open();
      }, reconnectDelay);
    }

    open();

    return {
      close: function () {
        closedManually = true;
        if (ws) ws.close();
      }
    };
  }

  const STATUS_META = {
    OUVERT: { label: 'Pool Ouvert', cls: 'bg-orange-100 text-orange-800 border-orange-200' },
    COMPLET_A_PREPARER: { label: 'Complet (À préparer)', cls: 'bg-blue-100 text-blue-800 border-blue-200' },
    PRET_ENLEVEMENT: { label: 'Prêt au dépôt', cls: 'bg-indigo-100 text-indigo-800 border-indigo-200' },
    EN_LIVRAISON: { label: 'En livraison tricycle', cls: 'bg-amber-100 text-amber-800 border-amber-200' },
    DISPONIBLE_AU_RELAIS: { label: 'Au comptoir Relais', cls: 'bg-green-100 text-green-800 border-green-200' },
    ARCHIVE_SOLDE: { label: 'Soldé / Clôturé', cls: 'bg-slate-200 text-slate-700 border-slate-300' },
    ANNULE_REMBOURSE: { label: 'Expiré (Remboursé)', cls: 'bg-red-100 text-red-700 border-red-200' },
    PAYEE_CONFIRMEE: { label: 'Payé MoMo', cls: 'bg-blue-100 text-blue-800 border-blue-200' },
    DISPONIBLE_RETRAIT: { label: 'Prêt au retrait', cls: 'bg-green-100 text-green-800 border-green-200' },
    RETIREE_AU_COMPTOIR: { label: 'Retiré au comptoir', cls: 'bg-slate-200 text-slate-700 border-slate-300' },
    LITIGE_AVARIE: { label: 'Litige avarie', cls: 'bg-red-100 text-red-800 border-red-200' },
    REMBOURSE_TIMEOUT: { label: 'Remboursé H-48', cls: 'bg-red-100 text-red-700 border-red-200' },
    EN_CONSTITUTION: { label: 'En constitution (<5)', cls: 'bg-orange-100 text-orange-800 border-orange-200' },
    PRETE_DEPART: { label: 'Prête au départ (≥5)', cls: 'bg-green-100 text-green-800 border-green-200' },
    EN_ROUTE: { label: 'Tricycle en route', cls: 'bg-amber-100 text-amber-800 border-amber-200' },
    LIVREE_AU_RELAIS: { label: 'Livrée au Relais', cls: 'bg-emerald-100 text-emerald-800 border-emerald-200' }
  };

  function renderStatusBadge(statut) {
    const meta = STATUS_META[statut] || { label: statut || '—', cls: 'bg-slate-100 text-slate-700 border-slate-200' };
    return `<span class="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-bold border ${meta.cls}">${escapeHtml(meta.label)}</span>`;
  }

  function renderQRCode(containerEl, text, size) {
    if (!containerEl) return;
    containerEl.innerHTML = '';
    const dim = size || 180;
    if (typeof global.QRCode === 'function') {
      new global.QRCode(containerEl, {
        text: String(text),
        width: dim,
        height: dim,
        colorDark: '#0F172A',
        colorLight: '#FFFFFF',
        correctLevel: global.QRCode.CorrectLevel.M
      });
    } else {
      // Fallback visuel propre si CDN QR indisponible hors-ligne
      containerEl.innerHTML = `
        <div class="p-4 border-2 border-dashed border-slate-300 rounded-xl bg-slate-50 text-center">
          <p class="text-xs font-bold text-slate-600 mb-1">TOKEN QR SÉCURISÉ</p>
          <p class="font-mono text-xs break-all text-slate-900 font-bold">${escapeHtml(text)}</p>
        </div>
      `;
    }
  }

  global.KABO = {
    formatFCFA: formatFCFA,
    formatNumber: formatNumber,
    escapeHtml: escapeHtml,
    formatTime: formatTime,
    formatDateTime: formatDateTime,
    apiFetch: apiFetch,
    playBeep: playBeep,
    vibrate: vibrate,
    showToast: showToast,
    connectWS: connectWS,
    renderStatusBadge: renderStatusBadge,
    renderQRCode: renderQRCode
  };
})(window);
