/* ==========================================================================
   Vitalink — Emergency Blood Donor Finder & Voluntary Donation Platform
   Modular Vanilla JavaScript Controller (Zero Frameworks, Zero Emojis)
   Features:
   - Fixed +91 10-Digit India Mobile Normalization
   - Persistent Laptop Storage (SQLite + 24h+ Post-Close localStorage & IndexedDB Cache)
   - Required Binary Gender (Male / Female Only) & Saved Login Identity (Never Asked Again)
   - Auto-Suggested Nearest Hospital / Blood Bank & Auto-Generated Emergency Summary
   - Subtle Custom Rolling Stepper & Count Animations
   - SVG Blood-Sack Refill Authentication Loading Meter (0% -> 100% Full)
   - Interactive Draggable + Shallow-Water Wave-Physics Theme Switch (#d02f3c <-> #260509)
   ========================================================================== */

(function () {
  "use strict";

  const TOKEN_STORAGE_KEY = "redobin_token";
  const THEME_STORAGE_KEY = "redobin_theme";
  const ACTIVE_SESSION_REQ_KEY = "redobin_active_req_id";
  const LAPTOP_CACHE_KEY = "redobin_laptop_cache_24h_v2";
  // 36-hour cache window renewed on tab close/hide guarantees >= 24 hours after closing
  const CACHE_TTL_MS = 36 * 60 * 60 * 1000;

  const IDB_NAME = "VitalinkLaptopStore";
  const IDB_STORE = "app_cache";

  const TRACKING_STAGE_ORDER = [
    "Request Submitted",
    "Finding Donors",
    "Donor Contacted",
    "Donation Coordinated",
    "Request Fulfilled",
  ];

  const ROTATING_BANK_QUESTIONS = [
    "Couldn't find bank nearby ?",
    "No banks near by ?",
    "Hospital blood bank out of required units ?",
    "Need compatible individual donors within 5 km right now ?",
  ];

  const state = {
    searchCenter: null,
    demoStatus: null,
    token:
      localStorage.getItem(TOKEN_STORAGE_KEY) ||
      sessionStorage.getItem(TOKEN_STORAGE_KEY) ||
      null,
    rememberSession: true,
    user: null,
    currentView: "home",
    coords: {
      latitude: 12.9716,
      longitude: 77.5946,
      granted: false,
    },
    hospitalsCache: [],
    suggestedHospitals: [],
    suggestedIndex: 0,
    selectedRadiusKm: 5,
    activeEmergencyContext: null,
    packsTouched: false,
    packGuidance: null,
    packGuidanceSeq: 0,
    packGuidanceTimer: null,
    litersPerPack: 0.45,
    donorDashboardCache: null,
    dashboardSnapshot: null,
    myRequestsSnapshot: null,
    leafletMap: null,
    leafletLayerGroup: null,
    rotatingTimer: null,
    rotatingIndex: 0,
    respondParams: null,
  };

  /* ------------------------------------------------------------------------
     1. DOM, Formatting, +91 Phone Helpers & Subtle Count Animations
     ------------------------------------------------------------------------ */
  function $(id) {
    return document.getElementById(id);
  }

  function escapeHtml(raw) {
    return String(raw == null ? "" : raw)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(message, variant) {
    const stack = $("toast-stack");
    if (!stack) return;
    const item = document.createElement("div");
    item.className = "toast" + (variant ? " " + variant : "");
    item.textContent = message;
    stack.appendChild(item);
    setTimeout(function () {
      if (item.parentNode) {
        item.parentNode.removeChild(item);
      }
    }, 4000);
  }

  function sanitizeIndia10Digits(raw) {
    let digits = String(raw || "").replace(/\D+/g, "");
    if (digits.length === 12 && digits.indexOf("91") === 0) {
      digits = digits.slice(2);
    } else if (digits.length === 11 && digits.indexOf("0") === 0) {
      digits = digits.slice(1);
    }
    if (digits.length > 10) {
      digits = digits.slice(-10);
    }
    return digits;
  }

  function formatIndiaMobileWithPrefix(raw) {
    const ten = sanitizeIndia10Digits(raw);
    return ten.length === 10 ? "+91" + ten : "";
  }

  function bindIndiaMobileInput(inputEl) {
    if (!inputEl) return;
    inputEl.addEventListener("input", function () {
      const cleaned = sanitizeIndia10Digits(inputEl.value);
      if (inputEl.value !== cleaned) {
        inputEl.value = cleaned;
      }
    });
  }

  function getCheckedRadioValue(groupName, fallback) {
    const checked = document.querySelector('input[name="' + groupName + '"]:checked');
    return checked ? checked.value : fallback || "male";
  }

  function setCheckedRadioValue(groupName, value) {
    const norm = value === "female" ? "female" : "male";
    const radios = document.querySelectorAll('input[name="' + groupName + '"]');
    for (let i = 0; i < radios.length; i++) {
      radios[i].checked = radios[i].value === norm;
    }
  }

  function formatDateShort(isoStr) {
    if (!isoStr) return "Not provided";
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return String(isoStr);
    return d.toLocaleDateString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
    });
  }

  function formatDateTimeShort(isoStr) {
    if (!isoStr) return "Immediate";
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return String(isoStr);
    return d.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  // Subtle custom count-up / count-down animation for dashboard & stat numbers
  const activeCountRafs = new WeakMap();
  function animateStatCounter(el, targetVal) {
    if (!el) return;
    const end = Math.max(0, Math.round(Number(targetVal) || 0));
    const start = Math.max(0, parseInt(el.textContent, 10) || 0);
    if (start === end) {
      el.textContent = String(end);
      return;
    }
    const prevRaf = activeCountRafs.get(el);
    if (prevRaf) cancelAnimationFrame(prevRaf);

    const duration = 420;
    const t0 = performance.now();
    function tick(now) {
      const p = Math.min(1, (now - t0) / duration);
      const eased = 1 - Math.pow(1 - p, 3);
      const cur = Math.round(start + (end - start) * eased);
      el.textContent = String(cur);
      if (p < 1) {
        activeCountRafs.set(el, requestAnimationFrame(tick));
      } else {
        el.textContent = String(end);
        activeCountRafs.delete(el);
      }
    }
    activeCountRafs.set(el, requestAnimationFrame(tick));
  }

  // Subtle custom vertical rolling digit stepper for Age & Blood Packs
  function setStepperValue(hiddenId, displayId, nextValue, direction) {
    const hidden = $(hiddenId);
    const display = $(displayId);
    if (!hidden || !display) return;
    hidden.value = String(nextValue);
    display.textContent = String(nextValue);
    if (direction) {
      display.classList.remove("roll-up", "roll-down");
      void display.offsetWidth;
      display.classList.add(direction > 0 ? "roll-up" : "roll-down");
    }
  }

  function bindAnimatedStepper(cfg) {
    const decBtn = $(cfg.decId);
    const incBtn = $(cfg.incId);
    const hidden = $(cfg.hiddenId);
    if (!decBtn || !incBtn || !hidden) return;

    function stepBy(delta) {
      const cur = parseInt(hidden.value, 10) || cfg.defaultVal;
      const next = Math.max(cfg.min, Math.min(cfg.max, cur + delta));
      if (next === cur) return;
      setStepperValue(cfg.hiddenId, cfg.displayId, next, delta);
      if (typeof cfg.onChange === "function") {
        cfg.onChange(next);
      }
    }

    decBtn.addEventListener("click", function () {
      stepBy(-1);
    });
    incBtn.addEventListener("click", function () {
      stepBy(1);
    });
  }

  /* ------------------------------------------------------------------------
     2. 24-Hour+ Laptop Persistent Cache (localStorage + IndexedDB Mirror)
     ------------------------------------------------------------------------ */
  function writeIdbSnapshot(record) {
    if (typeof indexedDB === "undefined") return;
    try {
      const req = indexedDB.open(IDB_NAME, 1);
      req.onupgradeneeded = function () {
        const db = req.result;
        if (!db.objectStoreNames.contains(IDB_STORE)) {
          db.createObjectStore(IDB_STORE);
        }
      };
      req.onsuccess = function () {
        const db = req.result;
        const tx = db.transaction(IDB_STORE, "readwrite");
        tx.objectStore(IDB_STORE).put(record, LAPTOP_CACHE_KEY);
      };
    } catch (_e) {
      /* fallback to localStorage */
    }
  }

  function readIdbSnapshot() {
    return new Promise(function (resolve) {
      if (typeof indexedDB === "undefined") {
        resolve(null);
        return;
      }
      try {
        const req = indexedDB.open(IDB_NAME, 1);
        req.onupgradeneeded = function () {
          const db = req.result;
          if (!db.objectStoreNames.contains(IDB_STORE)) {
            db.createObjectStore(IDB_STORE);
          }
        };
        req.onsuccess = function () {
          const db = req.result;
          const tx = db.transaction(IDB_STORE, "readonly");
          const getReq = tx.objectStore(IDB_STORE).get(LAPTOP_CACHE_KEY);
          getReq.onsuccess = function () {
            resolve(getReq.result || null);
          };
          getReq.onerror = function () {
            resolve(null);
          };
        };
        req.onerror = function () {
          resolve(null);
        };
      } catch (_e) {
        resolve(null);
      }
    });
  }

  function clearIdbSnapshot() {
    if (typeof indexedDB === "undefined") return;
    try {
      const req = indexedDB.open(IDB_NAME, 1);
      req.onsuccess = function () {
        const db = req.result;
        if (db.objectStoreNames.contains(IDB_STORE)) {
          const tx = db.transaction(IDB_STORE, "readwrite");
          tx.objectStore(IDB_STORE).delete(LAPTOP_CACHE_KEY);
        }
      };
    } catch (_e) {
      /* ignore */
    }
  }

  function persistLaptopCache() {
    if (!state.token || !state.rememberSession) return;
    const now = Date.now();
    const snapshot = {
      savedAt: now,
      expiresAt: now + CACHE_TTL_MS,
      coords: state.coords,
      user: state.user
        ? {
            id: state.user.id,
            name: state.user.name,
            email: state.user.email,
            phone: state.user.phone,
            phone_digits: state.user.phone_digits,
            role: state.user.role,
            age: state.user.age,
            gender: state.user.gender,
            blood_group: state.user.blood_group,
            city: state.user.city,
            location_consent: state.user.location_consent,
            latitude: state.user.latitude,
            longitude: state.user.longitude,
            has_donor_profile: state.user.has_donor_profile,
          }
        : null,
      dashboardSnapshot: state.dashboardSnapshot,
      suggestedHospitals: state.suggestedHospitals,
      myRequestsSnapshot: state.myRequestsSnapshot,
      donorDashboardCache: state.donorDashboardCache,
    };
    try {
      localStorage.setItem(LAPTOP_CACHE_KEY, JSON.stringify(snapshot));
    } catch (_e) {
      /* storage quota fallback */
    }
    writeIdbSnapshot(snapshot);
  }

  async function hydrateFromLaptopCache() {
    let parsed = null;
    try {
      const raw = localStorage.getItem(LAPTOP_CACHE_KEY);
      if (raw) parsed = JSON.parse(raw);
    } catch (_e) {
      parsed = null;
    }
    if (!parsed) {
      parsed = await readIdbSnapshot();
    }
    if (!parsed || !parsed.expiresAt || Date.now() > parsed.expiresAt) {
      localStorage.removeItem(LAPTOP_CACHE_KEY);
      clearIdbSnapshot();
      return false;
    }
    if (parsed.coords && typeof parsed.coords.latitude === "number") {
      state.coords = Object.assign({}, state.coords, parsed.coords);
    }
    if (parsed.user && state.token) {
      state.user = parsed.user;
    }
    if (parsed.dashboardSnapshot) state.dashboardSnapshot = parsed.dashboardSnapshot;
    if (Array.isArray(parsed.suggestedHospitals)) {
      state.suggestedHospitals = parsed.suggestedHospitals;
    }
    if (Array.isArray(parsed.myRequestsSnapshot)) {
      state.myRequestsSnapshot = parsed.myRequestsSnapshot;
    }
    if (parsed.donorDashboardCache) state.donorDashboardCache = parsed.donorDashboardCache;
    return Boolean(state.user && state.token);
  }

  function bindCacheLifecycleHooks() {
    // Stamp fresh >=24h expiry whenever user hides/closes tab or window
    window.addEventListener("pagehide", persistLaptopCache);
    window.addEventListener("beforeunload", persistLaptopCache);
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "hidden") {
        persistLaptopCache();
      }
    });
  }

  /* ------------------------------------------------------------------------
     3. SVG Blood-Sack Refill Authentication Loading Meter (Zero Emojis)
     ------------------------------------------------------------------------ */
  const sackMeterState = {
    running: false,
    progress: 0,
    phase: 0,
    rafId: null,
  };

  function renderBloodSackProgress(pct, statusText) {
    const clamped = Math.max(0, Math.min(100, pct));
    const wavePath = $("sack-liquid-wave");
    const pctText = $("sack-pct-text");
    const etaText = $("sack-eta-text");
    const barFill = $("sack-progress-fill");

    if (pctText) pctText.textContent = Math.round(clamped) + "%";
    if (barFill) barFill.style.width = clamped.toFixed(1) + "%";
    if (etaText && statusText) etaText.textContent = statusText;

    if (wavePath) {
      // Chamber spans y=28 (top, 100%) to y=126 (bottom, 0%) -> height = 98
      const topY = 126 - (clamped / 100) * 98;
      const amp = clamped >= 99.5 || clamped <= 0.5 ? 0 : 2.6;
      const w1 = Math.sin(sackMeterState.phase) * amp;
      const w2 = Math.cos(sackMeterState.phase + 1.4) * amp;
      const d =
        "M16," +
        (topY + w1).toFixed(2) +
        " C38," +
        (topY - w2).toFixed(2) +
        " 72," +
        (topY + w2).toFixed(2) +
        " 94," +
        (topY - w1).toFixed(2) +
        " L94,132 L16,132 Z";
      wavePath.setAttribute("d", d);
    }
  }

  async function runWithBloodSackLoader(actionLabel, asyncOperation) {
    const loaderBox = $("auth-blood-sack-loader");
    if (!loaderBox) {
      return asyncOperation();
    }

    loaderBox.classList.remove("hidden");
    sackMeterState.running = true;
    sackMeterState.progress = 0;
    const startTs = performance.now();
    const estTotalMs = 1150;

    function animateInFlight(now) {
      if (!sackMeterState.running) return;
      sackMeterState.phase += 0.16;
      const elapsed = now - startTs;
      // Smoothly approach 88% while awaiting backend response
      const target = 88 * (1 - Math.exp(-elapsed / 520));
      sackMeterState.progress = Math.max(sackMeterState.progress, target);
      const remainSec = Math.max(0.2, (estTotalMs - elapsed) / 1000);
      renderBloodSackProgress(
        sackMeterState.progress,
        actionLabel + " (~" + remainSec.toFixed(1) + "s remaining)"
      );
      sackMeterState.rafId = requestAnimationFrame(animateInFlight);
    }

    renderBloodSackProgress(2, actionLabel + " (~1.2s remaining)");
    sackMeterState.rafId = requestAnimationFrame(animateInFlight);

    try {
      const result = await asyncOperation();
      sackMeterState.running = false;
      if (sackMeterState.rafId) cancelAnimationFrame(sackMeterState.rafId);

      // Smoothly fill the blood sack from current level to 100% Full
      await new Promise(function (resolve) {
        const fromPct = sackMeterState.progress;
        const fillStart = performance.now();
        const fillDuration = 320;
        function finishFill(now) {
          sackMeterState.phase += 0.18;
          const t = Math.min(1, (now - fillStart) / fillDuration);
          const cur = fromPct + (100 - fromPct) * (1 - Math.pow(1 - t, 2));
          renderBloodSackProgress(
            cur,
            cur >= 99.5
              ? "Blood sack 100% full — Authentication complete"
              : "Completing blood sack refill..."
          );
          if (t < 1) {
            requestAnimationFrame(finishFill);
          } else {
            setTimeout(resolve, 220);
          }
        }
        requestAnimationFrame(finishFill);
      });

      loaderBox.classList.add("hidden");
      return result;
    } catch (err) {
      sackMeterState.running = false;
      if (sackMeterState.rafId) cancelAnimationFrame(sackMeterState.rafId);
      loaderBox.classList.add("hidden");
      throw err;
    }
  }

  /* ------------------------------------------------------------------------
     4. Authenticated Fetch Wrapper
     ------------------------------------------------------------------------ */
  function saveAuthToken(token, remember) {
    state.token = token;
    state.rememberSession = Boolean(remember);
    localStorage.removeItem(TOKEN_STORAGE_KEY);
    sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    if (token) {
      if (remember) {
        localStorage.setItem(TOKEN_STORAGE_KEY, token);
      } else {
        sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
      }
    }
  }

  function clearAuthSession() {
    state.token = null;
    state.user = null;
    state.donorDashboardCache = null;
    state.myRequestsSnapshot = null;
    localStorage.removeItem(TOKEN_STORAGE_KEY);
    sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    localStorage.removeItem(LAPTOP_CACHE_KEY);
    clearIdbSnapshot();
    syncAuthVisibility();
  }

  async function apiFetch(path, options) {
    const opts = Object.assign({ method: "GET", headers: {} }, options || {});
    const headers = Object.assign({ Accept: "application/json" }, opts.headers || {});
    if (opts.body && typeof opts.body === "object" && !(opts.body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    if (state.token) {
      headers.Authorization = "Bearer " + state.token;
    }
    opts.headers = headers;

    const res = await fetch(path, opts);
    let payload = null;
    const ctype = res.headers.get("content-type") || "";
    if (ctype.indexOf("application/json") !== -1) {
      payload = await res.json();
    } else {
      const txt = await res.text();
      payload = txt ? { detail: txt } : {};
    }

    if (!res.ok) {
      if (res.status === 401 && path !== "/auth/login") {
        clearAuthSession();
      }
      let msg = "Request failed (" + res.status + ")";
      if (payload && typeof payload.detail === "string") {
        msg = payload.detail;
      } else if (payload && Array.isArray(payload.detail) && payload.detail.length > 0) {
        const first = payload.detail[0];
        const field = Array.isArray(first.loc) ? first.loc[first.loc.length - 1] : "input";
        msg = field + ": " + (first.msg || "Invalid value");
      }
      const err = new Error(msg);
      err.status = res.status;
      throw err;
    }
    return payload;
  }

  /* ------------------------------------------------------------------------
     5. Interactive DRAGGABLE + Wave-Physics Theme Switch (#d02f3c <-> #260509)
     ------------------------------------------------------------------------ */
  const NUM_WAVE_COLS = 26;
  const waveHeights = new Float32Array(NUM_WAVE_COLS);
  const waveVelocities = new Float32Array(NUM_WAVE_COLS);

  const wavePhysicsEngine = {
    knobPos: 0,
    knobVel: 0,
    targetPos: 0,
    isDragging: false,
    activePointerId: null,
    dragStartX: 0,
    dragMovedPx: 0,
    baseLevel: 0.56,
    springK: 0.045,
    damping: 0.91,
    spread: 0.24,
    phase: 0,
    canvases: [],
  };

  function injectWaveSplash(centerRatio, impulse) {
    const centerIdx = Math.max(
      0,
      Math.min(NUM_WAVE_COLS - 1, Math.round(centerRatio * (NUM_WAVE_COLS - 1)))
    );
    for (let i = 0; i < NUM_WAVE_COLS; i++) {
      const dist = Math.abs(i - centerIdx);
      if (dist <= 5) {
        const falloff = Math.cos((dist / 6) * (Math.PI / 2));
        waveVelocities[i] += impulse * falloff;
      }
    }
  }

  function stepWavePhysics() {
    wavePhysicsEngine.phase += 0.065;

    if (!wavePhysicsEngine.isDragging) {
      const knobForce = (wavePhysicsEngine.targetPos - wavePhysicsEngine.knobPos) * 0.14;
      wavePhysicsEngine.knobVel = (wavePhysicsEngine.knobVel + knobForce) * 0.78;
      wavePhysicsEngine.knobPos += wavePhysicsEngine.knobVel;
      if (Math.abs(wavePhysicsEngine.targetPos - wavePhysicsEngine.knobPos) < 0.001) {
        wavePhysicsEngine.knobPos = wavePhysicsEngine.targetPos;
      }
    }

    for (let i = 0; i < NUM_WAVE_COLS; i++) {
      const ambient =
        Math.sin(wavePhysicsEngine.phase + i * 0.36) * 0.0022 +
        Math.cos(wavePhysicsEngine.phase * 0.7 - i * 0.22) * 0.0014;
      const force = -wavePhysicsEngine.springK * waveHeights[i] + ambient;
      waveVelocities[i] = (waveVelocities[i] + force) * wavePhysicsEngine.damping;
      waveHeights[i] += waveVelocities[i];
    }

    const leftDeltas = new Float32Array(NUM_WAVE_COLS);
    const rightDeltas = new Float32Array(NUM_WAVE_COLS);
    for (let pass = 0; pass < 2; pass++) {
      for (let i = 0; i < NUM_WAVE_COLS; i++) {
        if (i > 0) {
          leftDeltas[i] = wavePhysicsEngine.spread * (waveHeights[i] - waveHeights[i - 1]);
          waveVelocities[i - 1] += leftDeltas[i];
        }
        if (i < NUM_WAVE_COLS - 1) {
          rightDeltas[i] = wavePhysicsEngine.spread * (waveHeights[i] - waveHeights[i + 1]);
          waveVelocities[i + 1] += rightDeltas[i];
        }
      }
      for (let i = 0; i < NUM_WAVE_COLS; i++) {
        if (i > 0) waveHeights[i - 1] += leftDeltas[i];
        if (i < NUM_WAVE_COLS - 1) waveHeights[i + 1] += rightDeltas[i];
      }
    }

    for (let c = 0; c < wavePhysicsEngine.canvases.length; c++) {
      renderWaveSwitchCanvas(wavePhysicsEngine.canvases[c]);
    }
    requestAnimationFrame(stepWavePhysics);
  }

  function renderWaveSwitchCanvas(canvas) {
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const w = Math.max(Math.round(rect.width), 60);
    const h = Math.max(Math.round(rect.height), 28);
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
      canvas.width = w * dpr;
      canvas.height = h * dpr;
    }

    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, w, h);

    const pos = Math.max(0, Math.min(1, wavePhysicsEngine.knobPos));

    const bgGrad = ctx.createLinearGradient(0, 0, w, h);
    if (pos < 0.5) {
      bgGrad.addColorStop(0, "#FFF2F5");
      bgGrad.addColorStop(1, "#FFE0E7");
    } else {
      bgGrad.addColorStop(0, "#2A050A");
      bgGrad.addColorStop(1, "#470A14");
    }
    ctx.fillStyle = bgGrad;
    ctx.fillRect(0, 0, w, h);

    ctx.beginPath();
    ctx.moveTo(0, h);
    for (let i = 0; i < NUM_WAVE_COLS; i++) {
      const x = (i / (NUM_WAVE_COLS - 1)) * w;
      const y =
        h * (wavePhysicsEngine.baseLevel - 0.06 * pos) +
        waveHeights[NUM_WAVE_COLS - 1 - i] * h * 0.9 +
        Math.sin(wavePhysicsEngine.phase * 1.2 + i * 0.4) * 1.6;
      ctx.lineTo(x, y);
    }
    ctx.lineTo(w, h);
    ctx.closePath();
    ctx.fillStyle = pos < 0.5 ? "rgba(198, 40, 40, 0.34)" : "rgba(183, 28, 28, 0.52)";
    ctx.fill();

    ctx.beginPath();
    ctx.moveTo(0, h);
    for (let i = 0; i < NUM_WAVE_COLS; i++) {
      const x = (i / (NUM_WAVE_COLS - 1)) * w;
      const y = h * (wavePhysicsEngine.baseLevel - 0.04 * pos) + waveHeights[i] * h * 1.15;
      ctx.lineTo(x, y);
    }
    ctx.lineTo(w, h);
    ctx.closePath();
    const poolGrad = ctx.createLinearGradient(0, h * 0.35, 0, h);
    if (pos < 0.5) {
      poolGrad.addColorStop(0, "#E53935");
      poolGrad.addColorStop(1, "#C62828");
    } else {
      poolGrad.addColorStop(0, "#EF5350");
      poolGrad.addColorStop(1, "#7F0000");
    }
    ctx.fillStyle = poolGrad;
    ctx.fill();

    const knobRadius = Math.max(9, Math.round(h * 0.34));
    const pad = knobRadius + 4;
    const knobX = pad + pos * Math.max(4, w - pad * 2);
    const colIdx = Math.min(
      NUM_WAVE_COLS - 1,
      Math.max(0, Math.round(pos * (NUM_WAVE_COLS - 1)))
    );
    const waveOffset = waveHeights[colIdx] * h * 0.45;
    const knobY = h * 0.5 + Math.max(-3, Math.min(3, waveOffset));

    ctx.save();
    ctx.shadowColor = "rgba(0, 0, 0, 0.28)";
    ctx.shadowBlur = wavePhysicsEngine.isDragging ? 9 : 5;
    ctx.shadowOffsetY = 2;
    ctx.beginPath();
    ctx.arc(
      knobX,
      knobY,
      wavePhysicsEngine.isDragging ? knobRadius * 1.07 : knobRadius,
      0,
      Math.PI * 2
    );
    ctx.fillStyle = pos < 0.5 ? "#FFFFFF" : "#FFE4E8";
    ctx.fill();
    ctx.restore();

    ctx.save();
    ctx.translate(knobX, knobY);
    const s = knobRadius * 0.48;
    ctx.beginPath();
    ctx.moveTo(0, -s * 1.1);
    ctx.bezierCurveTo(s * 0.95, -s * 0.15, s * 0.95, s * 0.95, 0, s * 1.05);
    ctx.bezierCurveTo(-s * 0.95, s * 0.95, -s * 0.95, -s * 0.15, 0, -s * 1.1);
    ctx.closePath();
    ctx.fillStyle = pos < 0.5 ? "#d02f3c" : "#8E0000";
    ctx.fill();
    ctx.restore();

    ctx.restore();
  }

  function applyThemeState(themeName, animateSweep) {
    const normalized = themeName === "dark" ? "dark" : "light";
    const prevTheme = document.documentElement.getAttribute("data-theme") || "light";
    document.documentElement.setAttribute("data-theme", normalized);
    localStorage.setItem(THEME_STORAGE_KEY, normalized);

    wavePhysicsEngine.targetPos = normalized === "dark" ? 1 : 0;

    injectWaveSplash(
      normalized === "dark" ? 0.82 : 0.18,
      normalized === "dark" ? 0.16 : -0.16
    );

    if (animateSweep && prevTheme !== normalized) {
      const sweep = $("blood-wave-sweep");
      if (sweep) {
        sweep.classList.remove("sweep-wave-right", "sweep-wave-left");
        void sweep.offsetWidth;
        sweep.classList.add(normalized === "dark" ? "sweep-wave-right" : "sweep-wave-left");
        setTimeout(function () {
          sweep.classList.remove("sweep-wave-right", "sweep-wave-left");
        }, 850);
      }
    }
  }

  function toggleBloodWaveTheme(explicitTheme) {
    const current = document.documentElement.getAttribute("data-theme") || "light";
    const next =
      explicitTheme === "dark" || explicitTheme === "light"
        ? explicitTheme
        : current === "dark"
        ? "light"
        : "dark";
    applyThemeState(next, true);
  }

  function bindDraggableThemeSwitch(buttonEl) {
    if (!buttonEl) return;
    const canvas = buttonEl.querySelector(".blood-physics-canvas");
    if (canvas) {
      wavePhysicsEngine.canvases.push(canvas);
    }

    let lastRatio = wavePhysicsEngine.knobPos;

    function pointerClientXToRatio(clientX) {
      const rect = buttonEl.getBoundingClientRect();
      const pad = 14;
      const span = Math.max(12, rect.width - pad * 2);
      return Math.max(0, Math.min(1, (clientX - rect.left - pad) / span));
    }

    buttonEl.addEventListener("pointerdown", function (ev) {
      if (ev.button !== undefined && ev.button !== 0) return;
      ev.preventDefault();
      wavePhysicsEngine.isDragging = true;
      wavePhysicsEngine.activePointerId = ev.pointerId;
      wavePhysicsEngine.dragStartX = ev.clientX;
      wavePhysicsEngine.dragMovedPx = 0;
      lastRatio = wavePhysicsEngine.knobPos;
      buttonEl.classList.add("dragging-knob");
      if (buttonEl.setPointerCapture) {
        try {
          buttonEl.setPointerCapture(ev.pointerId);
        } catch (_e) {
          /* ignore */
        }
      }
      injectWaveSplash(wavePhysicsEngine.knobPos, 0.08);
    });

    buttonEl.addEventListener("pointermove", function (ev) {
      if (!wavePhysicsEngine.isDragging || ev.pointerId !== wavePhysicsEngine.activePointerId) {
        return;
      }
      const moved = Math.abs(ev.clientX - wavePhysicsEngine.dragStartX);
      if (moved > wavePhysicsEngine.dragMovedPx) {
        wavePhysicsEngine.dragMovedPx = moved;
      }
      if (wavePhysicsEngine.dragMovedPx >= 4) {
        const nextRatio = pointerClientXToRatio(ev.clientX);
        const delta = nextRatio - lastRatio;
        wavePhysicsEngine.knobPos = nextRatio;
        if (Math.abs(delta) > 0.004) {
          injectWaveSplash(nextRatio, Math.max(-0.14, Math.min(0.14, delta * 1.45)));
        }
        lastRatio = nextRatio;
      }
    });

    function finishPointerGesture(ev) {
      if (!wavePhysicsEngine.isDragging || ev.pointerId !== wavePhysicsEngine.activePointerId) {
        return;
      }
      buttonEl.classList.remove("dragging-knob");
      if (buttonEl.releasePointerCapture) {
        try {
          buttonEl.releasePointerCapture(ev.pointerId);
        } catch (_e) {
          /* ignore */
        }
      }
      const movedPx = wavePhysicsEngine.dragMovedPx;
      const releasedPos = wavePhysicsEngine.knobPos;
      wavePhysicsEngine.isDragging = false;
      wavePhysicsEngine.activePointerId = null;

      if (movedPx < 6) {
        toggleBloodWaveTheme();
      } else {
        applyThemeState(releasedPos >= 0.5 ? "dark" : "light", true);
      }
    }

    buttonEl.addEventListener("pointerup", finishPointerGesture);
    buttonEl.addEventListener("pointercancel", finishPointerGesture);
  }

  function initThemeEngine() {
    const savedTheme = localStorage.getItem(THEME_STORAGE_KEY) || "light";
    wavePhysicsEngine.knobPos = savedTheme === "dark" ? 1 : 0;
    wavePhysicsEngine.targetPos = wavePhysicsEngine.knobPos;
    applyThemeState(savedTheme, false);

    bindDraggableThemeSwitch($("header-theme-toggle"));
    bindDraggableThemeSwitch($("drawer-theme-toggle"));
    requestAnimationFrame(stepWavePhysics);
  }

  /* ------------------------------------------------------------------------
     6. Custom Long-Drag Pull-to-Refresh & Browser Geolocation Gate
     ------------------------------------------------------------------------ */
  function initPullToRefresh() {
    const shell = $("pull-shell");
    const pill = $("ptr-indicator");
    if (!shell || !pill) return;

    const REFRESH_THRESHOLD = 175;
    let startY = 0;
    let pulling = false;
    let pullDist = 0;

    window.addEventListener(
      "touchstart",
      function (ev) {
        if (window.scrollY <= 2 && ev.touches && ev.touches.length === 1) {
          startY = ev.touches[0].clientY;
          pulling = true;
          pullDist = 0;
          shell.style.transition = "none";
        }
      },
      { passive: true }
    );

    window.addEventListener(
      "touchmove",
      function (ev) {
        if (!pulling || !ev.touches || ev.touches.length !== 1) return;
        const dy = ev.touches[0].clientY - startY;
        if (dy <= 0 || window.scrollY > 2) {
          pullDist = 0;
          shell.style.transform = "";
          pill.style.opacity = "0";
          return;
        }
        pullDist = dy;
        const damped = Math.min(130, Math.pow(dy, 0.82));
        shell.style.transform = "translateY(" + damped.toFixed(1) + "px)";
        if (dy > 28) {
          pill.style.opacity = "1";
          pill.style.transform = "translate(-50%, 0)";
          if (dy >= REFRESH_THRESHOLD) {
            pill.classList.add("ready");
            pill.textContent = "Release now to refresh data";
          } else {
            pill.classList.remove("ready");
            pill.textContent = "Pull further down to refresh...";
          }
        }
      },
      { passive: true }
    );

    window.addEventListener("touchend", function () {
      if (!pulling) return;
      pulling = false;
      shell.style.transition = "transform 0.26s cubic-bezier(0.2, 0.8, 0.2, 1)";
      shell.style.transform = "";
      pill.style.opacity = "0";
      pill.style.transform = "translate(-50%, -80px)";
      const shouldRefresh = pullDist >= REFRESH_THRESHOLD;
      pullDist = 0;
      if (shouldRefresh) {
        refreshCurrentViewData();
        showToast("Live data refreshed.", "success");
      }
    });
  }

  function requestBrowserGeolocation(strictExitOnDeny) {
    return new Promise(function (resolve) {
      if (!navigator.geolocation) {
        resolve({ granted: false, coords: state.coords });
        return;
      }
      navigator.geolocation.getCurrentPosition(
        function (pos) {
          state.coords.latitude = Number(pos.coords.latitude.toFixed(5));
          state.coords.longitude = Number(pos.coords.longitude.toFixed(5));
          state.coords.granted = true;
          if ($("ds-lat")) $("ds-lat").value = state.coords.latitude;
          if ($("ds-lon")) $("ds-lon").value = state.coords.longitude;
          persistLaptopCache();
          resolve({ granted: true, coords: state.coords });
        },
        function (err) {
          if (strictExitOnDeny && err && err.code === 1) {
            showOnlySection("view-location-exit");
            resolve({ granted: false, deniedHard: true, coords: state.coords });
            return;
          }
          resolve({ granted: false, coords: state.coords });
        },
        { enableHighAccuracy: true, timeout: 6500, maximumAge: 60000 }
      );
    });
  }

  /* ------------------------------------------------------------------------
     7. View Router, Slide Drawer & Modal Dialog
     ------------------------------------------------------------------------ */
  const ALL_VIEW_IDS = [
    "view-location-exit",
    "view-recurring",
    "view-proof-review",
    "view-auth",
    "view-home",
    "view-request-blood",
    "view-find-donors",
    "view-donate-blood",
    "view-about",
    "view-profile",
    "view-donor-respond",
  ];

  function scrollToPageTop() {
    window.scrollTo(0, 0);
    if (document.documentElement) document.documentElement.scrollTop = 0;
    if (document.body) document.body.scrollTop = 0;
  }

  function showOnlySection(sectionId) {
    for (let i = 0; i < ALL_VIEW_IDS.length; i++) {
      const el = $(ALL_VIEW_IDS[i]);
      if (el) {
        el.classList.toggle("hidden", ALL_VIEW_IDS[i] !== sectionId);
      }
    }
    scrollToPageTop();
  }

  function closeDrawer() {
    if ($("settings-drawer")) $("settings-drawer").classList.remove("open");
    if ($("drawer-backdrop")) $("drawer-backdrop").classList.remove("open");
  }

  function openDrawer() {
    if ($("settings-drawer")) $("settings-drawer").classList.add("open");
    if ($("drawer-backdrop")) $("drawer-backdrop").classList.add("open");
  }

  function openModal(title, htmlContent) {
    const overlay = $("app-modal");
    if (!overlay) return;
    $("modal-title").textContent = title;
    $("modal-body").innerHTML = htmlContent;
    overlay.classList.remove("hidden");
  }

  function closeModal() {
    if ($("app-modal")) $("app-modal").classList.add("hidden");
  }

  function syncAuthVisibility() {
    const isLogged = Boolean(state.token && state.user);
    const authEls = document.querySelectorAll(".auth-only");
    for (let i = 0; i < authEls.length; i++) {
      authEls[i].classList.toggle("hidden", !isLogged);
    }
    const role = isLogged ? state.user.role : null;
    document.querySelectorAll(".hospital-only").forEach(function (el) {
      el.classList.toggle("hidden", role !== "hospital");
    });
    document.querySelectorAll(".admin-only").forEach(function (el) {
      el.classList.toggle("hidden", role !== "admin");
    });
    const navBtn = $("nav-auth-btn");
    if (navBtn) {
      if (isLogged) {
        const firstName = (state.user.name || "Account").split(" ")[0];
        navBtn.textContent = firstName + " (Logout)";
        navBtn.className = "btn btn-outline btn-sm";
      } else {
        navBtn.textContent = "Login";
        navBtn.className = "btn btn-primary btn-sm";
      }
    }
  }

  function renderSavedIdentityStrip(targetId) {
    const el = $(targetId);
    if (!el || !state.user) return;
    const u = state.user;
    const genderLabel = u.gender === "female" ? "Female" : u.gender === "male" ? "Male" : "";
    const tenDigits = sanitizeIndia10Digits(u.phone_digits || u.phone);
    el.innerHTML =
      (u.blood_group ? '<span class="blood-badge">' + escapeHtml(u.blood_group) + "</span>" : "") +
      '<strong style="font-size:0.9rem;">' +
      escapeHtml(u.name) +
      "</strong>" +
      (u.age ? '<span class="pill pill-stage">' + escapeHtml(u.age) + " yrs" + (genderLabel ? " · " + genderLabel : "") + "</span>" : "") +
      '<span style="font-size:0.82rem;color:var(--text-muted);">+91 ' +
      escapeHtml(tenDigits) +
      "</span>";
  }

  function navigateTo(viewKey) {
    closeDrawer();
    if (viewKey !== "find-donors") state.searchCenter = null;

    const protectedViews = ["home", "request-blood", "donate-blood", "profile", "recurring", "proof-review"];
    if (!state.token && protectedViews.indexOf(viewKey) !== -1) {
      state.currentView = "auth";
      showOnlySection("view-auth");
      highlightNav("home");
      return;
    }

    state.currentView = viewKey;
    highlightNav(viewKey);

    if (viewKey === "auth") {
      showOnlySection("view-auth");
      return;
    }
    if (viewKey === "home") {
      showOnlySection("view-home");
      loadHomeDashboard();
      return;
    }
    if (viewKey === "request-blood") {
      showOnlySection("view-request-blood");
      prepareEmergencyRequestView();
      return;
    }
    if (viewKey === "find-donors") {
      showOnlySection("view-find-donors");
      if (state.user && state.user.blood_group && !state.activeEmergencyContext) {
        if ($("fd-blood-group")) $("fd-blood-group").value = state.user.blood_group;
      }
      loadFindDonorsAndMap();
      loadHospitalsDirectory();
      return;
    }
    if (viewKey === "donate-blood") {
      showOnlySection("view-donate-blood");
      loadDonorDashboard();
      return;
    }
    if (viewKey === "about") {
      showOnlySection("view-about");
      return;
    }
    if (viewKey === "profile") {
      showOnlySection("view-profile");
      loadProfileEditor();
      return;
    }
    if (viewKey === "recurring") {
      showOnlySection("view-recurring");
      prepareRecurringForm();
      loadRecurringPlans();
      return;
    }
    if (viewKey === "proof-review") {
      showOnlySection("view-proof-review");
      loadProofReviews();
      return;
    }
  }

  function highlightNav(viewKey) {
    const links = document.querySelectorAll("[data-nav]");
    for (let i = 0; i < links.length; i++) {
      const target = links[i].getAttribute("data-nav");
      if (links[i].classList.contains("nav-link") || links[i].classList.contains("drawer-item")) {
        links[i].classList.toggle("active", target === viewKey);
      }
    }
  }

  function refreshCurrentViewData() {
    if (state.currentView === "home") loadHomeDashboard();
    else if (state.currentView === "request-blood") prepareEmergencyRequestView();
    else if (state.currentView === "find-donors") {
      loadFindDonorsAndMap();
      loadHospitalsDirectory();
    } else if (state.currentView === "donate-blood") loadDonorDashboard();
    else if (state.currentView === "profile") loadProfileEditor();
    if (state.token) refreshNotificationBadge();
  }

  /* ------------------------------------------------------------------------
     8. Authentication, +91 Sign-Up, Blood-Sack Meter & Profile
     ------------------------------------------------------------------------ */
  function switchAuthMode(mode) {
    if ($("auth-switch-login")) $("auth-switch-login").classList.toggle("active", mode === "login");
    if ($("auth-switch-signup")) $("auth-switch-signup").classList.toggle("active", mode === "signup");
    if ($("auth-switch-forgot")) $("auth-switch-forgot").classList.toggle("active", mode === "forgot");
    if ($("form-login")) $("form-login").classList.toggle("hidden", mode !== "login");
    if ($("form-signup")) $("form-signup").classList.toggle("hidden", mode !== "signup");
    if ($("box-forgot")) $("box-forgot").classList.toggle("hidden", mode !== "forgot");
  }

  async function loadAuthenticatedSession() {
    if (!state.token) {
      syncAuthVisibility();
      return false;
    }
    try {
      const profile = await apiFetch("/api/platform/profile");
      state.user = profile;
      if (profile.latitude != null && profile.longitude != null) {
        state.coords.latitude = profile.latitude;
        state.coords.longitude = profile.longitude;
      }
      syncAuthVisibility();
      persistLaptopCache();
      refreshNotificationBadge();
      return true;
    } catch (_err) {
      clearAuthSession();
      return false;
    }
  }

  function bindAuthForms() {
    bindIndiaMobileInput($("su-phone"));
    bindIndiaMobileInput($("pf-phone"));

    bindAnimatedStepper({
      decId: "su-age-dec",
      incId: "su-age-inc",
      hiddenId: "su-age",
      displayId: "su-age-display",
      min: 18,
      max: 65,
      defaultVal: 24,
    });

    bindAnimatedStepper({
      decId: "pf-age-dec",
      incId: "pf-age-inc",
      hiddenId: "pf-age",
      displayId: "pf-age-display",
      min: 1,
      max: 110,
      defaultVal: 24,
    });

    if ($("auth-switch-login")) {
      $("auth-switch-login").addEventListener("click", function () {
        switchAuthMode("login");
      });
    }
    if ($("auth-switch-signup")) {
      $("auth-switch-signup").addEventListener("click", function () {
        switchAuthMode("signup");
      });
    }
    if ($("auth-switch-forgot")) {
      $("auth-switch-forgot").addEventListener("click", function () {
        switchAuthMode("forgot");
      });
    }

    // Login Form with Blood-Sack Refill Loading Meter
    const loginForm = $("form-login");
    if (loginForm) {
      loginForm.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const btn = $("btn-login-submit");
        const remember = $("login-remember") ? $("login-remember").checked : true;
        try {
          if (btn) btn.disabled = true;
          // Sign-in does not need location. A refused location only limits nearby results.
          await requestBrowserGeolocation(false);

          await runWithBloodSackLoader("Authenticating & refilling blood sack", async function () {
            const tokRes = await apiFetch("/auth/login", {
              method: "POST",
              body: {
                email: $("login-email").value.trim(),
                password: $("login-password").value,
              },
            });
            saveAuthToken(tokRes.access_token, remember);
            await loadAuthenticatedSession();
          });

          $("login-password").value = "";
          showToast("Signed in! Session cached for 24+ hours.", "success");
          navigateTo("home");
        } catch (err) {
          showToast(err.message, "error");
        } finally {
          if (btn) btn.disabled = false;
        }
      });
    }

    // Sign-Up Form (+91 fixed, binary Male/Female required, Age saved, Blood-Sack Meter)
    const signupForm = $("form-signup");
    if (signupForm) {
      signupForm.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const btn = $("btn-signup-submit");
        const consent = $("su-loc-consent") ? $("su-loc-consent").checked : false;
        if (!consent) {
          showOnlySection("view-location-exit");
          return;
        }

        const formattedPhone = formatIndiaMobileWithPrefix($("su-phone").value);
        if (!formattedPhone) {
          showToast("Enter a valid 10-digit Indian mobile number.", "error");
          return;
        }
        const chosenGender = getCheckedRadioValue("su-gender-radio", "male");

        try {
          if (btn) btn.disabled = true;
          const locRes = await requestBrowserGeolocation(true);
          if (locRes.deniedHard) return;

          await runWithBloodSackLoader("Creating profile & refilling blood sack", async function () {
            const res = await apiFetch("/api/platform/signup", {
              method: "POST",
              body: {
                name: $("su-name").value.trim(),
                email: $("su-email").value.trim(),
                phone: formattedPhone,
                password: $("su-password").value,
                confirm_password: $("su-confirm").value,
                age: Number($("su-age").value) || 24,
                gender: chosenGender,
                blood_group: $("su-blood").value,
                city: $("su-city").value.trim(),
                location_consent: true,
                latitude: state.coords.latitude,
                longitude: state.coords.longitude,
              },
            });
            saveAuthToken(res.access_token, true);
            await loadAuthenticatedSession();
          });

          $("su-password").value = "";
          $("su-confirm").value = "";
          showToast("Account saved on laptop with 24h+ cache!", "success");
          navigateTo("home");
        } catch (err) {
          showToast(err.message, "error");
        } finally {
          if (btn) btn.disabled = false;
        }
      });
    }

    // Forgot Password Step 1 & Step 2
    const forgotReqForm = $("form-forgot-request");
    if (forgotReqForm) {
      forgotReqForm.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        try {
          const res = await runWithBloodSackLoader("Generating reset token", function () {
            return apiFetch("/api/platform/forgot-password", {
              method: "POST",
              body: { email: $("fp-email").value.trim() },
            });
          });
          const resetForm = $("form-forgot-reset");
          const notice = $("fp-token-notice");
          if (resetForm) resetForm.classList.remove("hidden");
          if (notice) {
            if (res.reset_token) {
              notice.innerHTML =
                "<strong>One-Time Reset Token (15 min):</strong> <code>" +
                escapeHtml(res.reset_token) +
                "</code>";
              $("fp-token").value = res.reset_token;
            } else {
              notice.textContent = res.message;
            }
          }
          showToast("Password reset token ready.", "success");
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    }

    const forgotResetForm = $("form-forgot-reset");
    if (forgotResetForm) {
      forgotResetForm.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        try {
          const res = await runWithBloodSackLoader("Updating account password", function () {
            return apiFetch("/api/platform/reset-password", {
              method: "POST",
              body: {
                token: $("fp-token").value.trim(),
                new_password: $("fp-new-pw").value,
                confirm_password: $("fp-confirm-pw").value,
              },
            });
          });
          $("fp-new-pw").value = "";
          $("fp-confirm-pw").value = "";
          forgotResetForm.classList.add("hidden");
          showToast(res.message, "success");
          switchAuthMode("login");
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    }

    // Profile Editor Form
    const profileForm = $("form-edit-profile");
    if (profileForm) {
      profileForm.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const formattedPhone = formatIndiaMobileWithPrefix($("pf-phone").value);
        if (!formattedPhone) {
          showToast("Enter a valid 10-digit Indian mobile number.", "error");
          return;
        }
        try {
          const consent = $("pf-loc-consent").checked;
          if (consent) {
            await requestBrowserGeolocation(false);
          }
          const updated = await apiFetch("/api/platform/profile", {
            method: "PUT",
            body: {
              name: $("pf-name").value.trim(),
              phone: formattedPhone,
              age: Number($("pf-age").value) || 24,
              gender: getCheckedRadioValue("pf-gender-radio", "male"),
              blood_group: $("pf-blood").value,
              city: $("pf-city").value.trim() || "India",
              location_consent: consent,
              latitude: consent ? state.coords.latitude : null,
              longitude: consent ? state.coords.longitude : null,
            },
          });
          state.user = updated;
          syncAuthVisibility();
          persistLaptopCache();
          showToast("Profile updated on laptop & 24h cache.", "success");
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    }
  }

  async function loadProfileEditor() {
    try {
      const p = state.user || (await apiFetch("/api/platform/profile"));
      state.user = p;
      $("pf-name").value = p.name || "";
      $("pf-email").value = p.email || "";
      $("pf-phone").value = sanitizeIndia10Digits(p.phone_digits || p.phone);
      $("pf-city").value = p.city || "";
      if (p.blood_group) $("pf-blood").value = p.blood_group;
      setStepperValue("pf-age", "pf-age-display", p.age || 24, 0);
      setCheckedRadioValue("pf-gender-radio", p.gender);
      $("pf-loc-consent").checked = Boolean(p.location_consent);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function performLogout() {
    try {
      if (state.token) {
        await apiFetch("/auth/logout", { method: "POST" });
      }
    } catch (_e) {
      /* ignore */
    }
    clearAuthSession();
    closeDrawer();
    showToast("Logged out and cleared local cache.");
    showOnlySection("view-auth");
  }

  /* ------------------------------------------------------------------------
     9. Main Dashboard (Animated Real SQLite Counters + Cached Instant Render)
     ------------------------------------------------------------------------ */
  function renderDashboardPayload(data) {
    if (!data) return;
    const st = data.stats || {};
    animateStatCounter($("stat-active-requests"), st.active_emergency_requests || 0);
    animateStatCounter($("stat-nearby-donors"), st.nearby_available_donors || 0);
    animateStatCounter($("stat-total-donors"), st.total_registered_donors || 0);
    animateStatCounter($("stat-fulfilled-requests"), st.fulfilled_requests || 0);
    renderDashboardActiveRequests(data.active_requests || []);
  }

  async function loadHomeDashboard() {
    const welcomeEl = $("dashboard-welcome-heading");
    if (welcomeEl && state.user) {
      welcomeEl.textContent = "Welcome back, " + state.user.name + "!";
    }
    if (state.dashboardSnapshot) {
      renderDashboardPayload(state.dashboardSnapshot);
    }

    try {
      const q =
        "?latitude=" +
        encodeURIComponent(state.coords.latitude) +
        "&longitude=" +
        encodeURIComponent(state.coords.longitude) +
        "&radius_km=5.0";
      const data = await apiFetch("/api/platform/dashboard" + q);
      state.dashboardSnapshot = data;
      renderDashboardPayload(data);
      persistLaptopCache();
      await checkActiveLiveLocationBanner();
    } catch (err) {
      if (!state.dashboardSnapshot) showToast(err.message, "error");
    }
  }

  function renderDashboardActiveRequests(requests) {
    const container = $("dashboard-active-requests");
    if (!container) return;
    if (!requests.length) {
      container.innerHTML =
        '<div class="empty-box" style="grid-column:1 / -1;">' +
        "<h3>No Open Emergency Requests Right Now</h3>" +
        "<p>When someone submits an urgent blood request, it will appear here in real time.</p>" +
        "</div>";
      return;
    }

    container.innerHTML = requests
      .map(function (req) {
        return (
          '<article class="donor-card">' +
          '  <div class="donor-card-top">' +
          "    <div>" +
          '      <span class="pill pill-stage">' +
          escapeHtml(req.request_code) +
          " · " +
          escapeHtml(req.tracking_stage) +
          "</span>" +
          '      <h3 style="margin:0.45rem 0 0.15rem;font-size:1.05rem;">' +
          escapeHtml(req.hospital_name) +
          "</h3>" +
          '      <p class="section-sub" style="font-size:0.82rem;">' +
          escapeHtml(req.emergency_description || req.patient_name) +
          "</p>" +
          "    </div>" +
          '    <span class="blood-badge">' +
          escapeHtml(req.blood_group) +
          "</span>" +
          "  </div>" +
          '  <div style="display:flex;gap:0.5rem;flex-wrap:wrap;margin-top:0.25rem;">' +
          '    <button type="button" class="btn btn-primary btn-sm js-jump-req-donors" ' +
          '      data-id="' +
          req.id +
          '" data-bg="' +
          escapeHtml(req.blood_group) +
          '" data-units="' +
          req.units_needed +
          '" data-age="' +
          (req.patient_age || "") +
          '" data-hosp="' +
          escapeHtml(req.hospital_name) +
          '" data-loc="' +
          escapeHtml(req.hospital_location) +
          '" data-lat="' +
          req.latitude +
          '" data-lon="' +
          req.longitude +
          '" data-desc="' +
          escapeHtml(req.emergency_description || "") +
          '">Find Compatible Donors</button>' +
          "  </div>" +
          "</article>"
        );
      })
      .join("");

    const btns = container.querySelectorAll(".js-jump-req-donors");
    for (let i = 0; i < btns.length; i++) {
      btns[i].addEventListener("click", function () {
        const b = this;
        state.activeEmergencyContext = {
          request_id: Number(b.getAttribute("data-id")),
          blood_group: b.getAttribute("data-bg"),
          units_needed: Number(b.getAttribute("data-units")) || 1,
          patient_age: b.getAttribute("data-age") ? Number(b.getAttribute("data-age")) : null,
          hospital_name: b.getAttribute("data-hosp"),
          hospital_location: b.getAttribute("data-loc"),
          latitude: Number(b.getAttribute("data-lat")) || state.coords.latitude,
          longitude: Number(b.getAttribute("data-lon")) || state.coords.longitude,
          emergency_description: b.getAttribute("data-desc") || "",
        };
        if ($("fd-blood-group")) {
          $("fd-blood-group").value = state.activeEmergencyContext.blood_group;
        }
        state.searchCenter = {
            latitude: state.activeEmergencyContext.latitude,
            longitude: state.activeEmergencyContext.longitude,
          };
        navigateTo("find-donors");
      });
    }
  }

  async function checkActiveLiveLocationBanner() {
    const banner = $("home-live-sharing-banner");
    if (!banner) return;
    const savedId = localStorage.getItem(ACTIVE_SESSION_REQ_KEY);
    if (!savedId) {
      banner.classList.add("hidden");
      return;
    }
    try {
      const sess = await apiFetch("/api/hub/request-session/" + encodeURIComponent(savedId));
      if (!sess.location_sharing_active || !sess.shared_locations) {
        banner.classList.add("hidden");
        if (sess.request_status === "fulfilled" || sess.request_status === "closed") {
          localStorage.removeItem(ACTIVE_SESSION_REQ_KEY);
        }
        return;
      }
      const dLoc = sess.shared_locations.donor;
      const rLoc = sess.shared_locations.requester;
      const distKm = sess.shared_locations.distance_km;
      const osmRouteUrl =
        "https://www.openstreetmap.org/directions?engine=fossgis_osrm_car&route=" +
        encodeURIComponent(
          Number(dLoc.latitude).toFixed(5) +
            "," +
            Number(dLoc.longitude).toFixed(5) +
            ";" +
            Number(rLoc.latitude).toFixed(5) +
            "," +
            Number(rLoc.longitude).toFixed(5)
        );
      banner.classList.remove("hidden");
      banner.innerHTML =
        '<div style="display:flex;align-items:center;justify-content:space-between;gap:0.8rem;flex-wrap:wrap;">' +
        "  <div>" +
        '    <strong style="color:var(--success);display:block;">Live Donor Coordination Active (' +
        escapeHtml(String(distKm)) +
        " km apart)</strong>" +
        '    <span style="font-size:0.85rem;color:var(--text-muted);">Donor ' +
        escapeHtml(dLoc.name) +
        " (" +
        escapeHtml(dLoc.blood_group || "") +
        ") accepted your request. Live coordinates shared until transfusion handoff completes.</span>" +
        "  </div>" +
        '  <div style="display:flex;gap:0.5rem;flex-wrap:wrap;">' +
        '    <a href="' +
        osmRouteUrl +
        '" target="_blank" rel="noopener noreferrer" class="btn btn-outline btn-sm">Open Live Route Map</a>' +
        '    <button id="btn-end-live-sharing" type="button" class="btn btn-success btn-sm">Blood Accepted - End Location Sharing</button>' +
        "  </div>" +
        "</div>";

      const endBtn = $("btn-end-live-sharing");
      if (endBtn) {
        endBtn.addEventListener("click", async function () {
          try {
            await apiFetch("/api/hub/complete-blood-accepted", {
              method: "POST",
              body: { request_id: Number(savedId) },
            });
            localStorage.removeItem(ACTIVE_SESSION_REQ_KEY);
            banner.classList.add("hidden");
            showToast("Blood Accepted confirmed. Live location sharing stopped.", "success");
            loadHomeDashboard();
          } catch (err) {
            showToast(err.message, "error");
          }
        });
      }
    } catch (_e) {
      banner.classList.add("hidden");
    }
  }

  /* ------------------------------------------------------------------------
     10. Instant Emergency Request (Auto-Suggested Hospital + Auto Summary)
     ------------------------------------------------------------------------ */
  function currentSuggestedHospital() {
    if (!state.suggestedHospitals || !state.suggestedHospitals.length) return null;
    return state.suggestedHospitals[state.suggestedIndex % state.suggestedHospitals.length];
  }

  function readEmergencyDescription() {
    const el = $("er-description");
    return el ? el.value.trim() : "";
  }

  function readEmergencyPacks() {
    return Number(($("er-units") || {}).value) || 2;
  }

  function updateLitersDisplay() {
    const litersEl = $("er-liters-text");
    if (!litersEl) return;
    const packs = readEmergencyPacks();
    const perPack = Number(state.litersPerPack) || 0.45;
    litersEl.textContent =
      "Total: " +
      packs +
      " pack(s) = about " +
      (packs * perPack).toFixed(2) +
      " L of blood (1 pack is about " +
      perPack.toFixed(2) +
      " L).";
  }

  function updateDescriptionCounter() {
    const el = $("er-description");
    const counter = $("er-description-count");
    if (el && counter) counter.textContent = String(el.value.length);
  }

  function setEmergencyPacks(nextValue, direction) {
    const clamped = Math.max(1, Math.min(50, Number(nextValue) || 1));
    setStepperValue("er-units", "er-packs-display", clamped, direction || 0);
  }

  function renderPackSuggestion(g) {
    const box = $("er-pack-suggestion");
    const text = $("er-pack-suggestion-text");
    if (!box || !text) return;
    text.textContent =
      "Suggested: " +
      g.suggested_packs +
      " pack(s), about " +
      Number(g.suggested_liters).toFixed(2) +
      " L. " +
      g.reason +
      " You can change the number of packs below. The doctor makes the final decision.";
    box.classList.remove("hidden");
  }

  function hidePackSuggestion() {
    const box = $("er-pack-suggestion");
    if (box) box.classList.add("hidden");
    state.packGuidance = null;
  }

  async function refreshPackGuidance() {
    const description = readEmergencyDescription();
    const seq = ++state.packGuidanceSeq;

    if (description.length < 3) {
      hidePackSuggestion();
      if (!state.packsTouched) setEmergencyPacks(2, 0);
      refreshEmergencyAutoPreview();
      return;
    }

    try {
      const guidance = await apiFetch(
        "/api/platform/pack-guidance?description=" + encodeURIComponent(description)
      );
      if (seq !== state.packGuidanceSeq) return; // a newer description was typed meanwhile
      state.packGuidance = guidance;
      if (Number(guidance.liters_per_pack) > 0) {
        state.litersPerPack = Number(guidance.liters_per_pack);
      }
      renderPackSuggestion(guidance);
      if (!state.packsTouched) setEmergencyPacks(guidance.suggested_packs, 0);
    } catch (_e) {
      if (seq !== state.packGuidanceSeq) return;
      hidePackSuggestion();
    }
    refreshEmergencyAutoPreview();
  }

  function refreshEmergencyAutoPreview() {
    const u = state.user || {};
    const packs = readEmergencyPacks();
    const hosp = currentSuggestedHospital();
    const hospName = hosp ? hosp.name : "Nearest Verified Blood Bank";
    const hospMeta = hosp
      ? hosp.address + " · " + hosp.distance_km + " km away" + (hosp.verified ? " · Verified" : "")
      : "Auto-locating closest facility";

    if ($("er-suggested-hosp-name")) $("er-suggested-hosp-name").textContent = hospName;
    if ($("er-suggested-hosp-meta")) $("er-suggested-hosp-meta").textContent = hospMeta;

    const genderChoice = document.querySelector('input[name="er-gender"]:checked');
    const genderLabel = genderChoice ? (genderChoice.value === "female" ? "Female" : "Male") : "gender not set";
    const ageField = $("er-patient-age") ? $("er-patient-age").value.trim() : "";
    const ageVal = ageField ? ageField : "age not set";
    const bgVal = ($("er-blood-group") && $("er-blood-group").value) || "blood group not set";
    const tenDigits = sanitizeIndia10Digits(u.phone_digits || u.phone);
    const perPack = Number(state.litersPerPack) || 0.45;
    const reason = readEmergencyDescription();

    const previewEl = $("er-auto-description-preview");
    if (previewEl) {
      previewEl.textContent =
        (u.name || "Requester") +
        " (" +
        ageVal +
        " yrs, " +
        genderLabel +
        ") urgently requires " +
        packs +
        " pack(s) (about " +
        (packs * perPack).toFixed(2) +
        " L) of " +
        bgVal +
        " blood at " +
        hospName +
        " (+91 " +
        tenDigits +
        ").\n" +
        "Reason / how it happened: " +
        (reason || "(not entered yet)");
    }
    updateLitersDisplay();
  }

  async function prepareEmergencyRequestView() {
    renderSavedIdentityStrip("er-saved-profile-strip");
    refreshEmergencyAutoPreview();

    try {
      const sug = await apiFetch(
        "/api/platform/suggest-hospital?latitude=" +
          encodeURIComponent(state.coords.latitude) +
          "&longitude=" +
          encodeURIComponent(state.coords.longitude)
      );
      state.suggestedHospitals = sug.alternatives || (sug.suggested ? [sug.suggested] : []);
      state.suggestedIndex = 0;
      refreshEmergencyAutoPreview();
      persistLaptopCache();
    } catch (_e) {
      refreshEmergencyAutoPreview();
    }

    await loadMyRequestsTracker();
  }

  function startRotatingBankQuestions() {
    if (state.rotatingTimer) clearInterval(state.rotatingTimer);
    const el = $("rotating-question-text");
    if (!el) return;
    state.rotatingTimer = setInterval(function () {
      state.rotatingIndex = (state.rotatingIndex + 1) % ROTATING_BANK_QUESTIONS.length;
      el.textContent = ROTATING_BANK_QUESTIONS[state.rotatingIndex];
    }, 2600);
  }

  function bindEmergencyRequestControls() {
    bindAnimatedStepper({
      decId: "er-packs-dec",
      incId: "er-packs-inc",
      hiddenId: "er-units",
      displayId: "er-packs-display",
      min: 1,
      max: 50,
      defaultVal: 2,
      onChange: function () {
        state.packsTouched = true;
        refreshEmergencyAutoPreview();
      },
    });

    if ($("btn-er-cycle-hosp")) {
      $("btn-er-cycle-hosp").addEventListener("click", function () {
        if (!state.suggestedHospitals.length) return;
        state.suggestedIndex = (state.suggestedIndex + 1) % state.suggestedHospitals.length;
        refreshEmergencyAutoPreview();
      });
    }

    if ($("btn-er-detect-gps")) {
      $("btn-er-detect-gps").addEventListener("click", async function () {
        await requestBrowserGeolocation(false);
        await prepareEmergencyRequestView();
        showToast("Nearest hospital suggestion updated from GPS.", "success");
      });
    }

    if ($("btn-quick-7km-bank-check")) {
      $("btn-quick-7km-bank-check").addEventListener("click", async function () {
        const hosp = currentSuggestedHospital();
        const lat = hosp ? hosp.latitude : state.coords.latitude;
        const lon = hosp ? hosp.longitude : state.coords.longitude;
        try {
          const data = await apiFetch(
            "/api/hub/search-banks?latitude=" +
              encodeURIComponent(lat) +
              "&longitude=" +
              encodeURIComponent(lon) +
              "&radius_km=7.0"
          );
          const box = $("er-7km-bank-box");
          const list = $("er-7km-bank-list");
          if (box) box.classList.remove("hidden");
          startRotatingBankQuestions();

          if (!data.banks_found || !data.banks || !data.banks.length) {
            list.innerHTML =
              '<div class="empty-box" style="padding:1.1rem;">' +
              "<strong>No blood bank found within 7 km radius.</strong>" +
              '<p style="margin:0.35rem 0 0;">Click below to search compatible individual donors within 5 km.</p>' +
              "</div>";
          } else {
            list.innerHTML = data.banks
              .map(function (b) {
                return (
                  '<div class="donor-card" style="margin-bottom:0.55rem;padding:0.85rem;">' +
                  "  <div><strong>" +
                  escapeHtml(b.name) +
                  "</strong> · <span class='pill pill-verified'>" +
                  b.distance_km +
                  " km away</span></div>" +
                  "</div>"
                );
              })
              .join("");
          }
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    }

    if ($("btn-7km-jump-donors")) {
      $("btn-7km-jump-donors").addEventListener("click", function () {
        state.selectedRadiusKm = 5;
        if (state.user && state.user.blood_group && $("fd-blood-group")) {
          $("fd-blood-group").value = state.user.blood_group;
        }
        navigateTo("find-donors");
      });
    }

    const descEl = $("er-description");
    if (descEl) {
      descEl.addEventListener("input", function () {
        updateDescriptionCounter();
        refreshEmergencyAutoPreview();
        clearTimeout(state.packGuidanceTimer);
        state.packGuidanceTimer = setTimeout(refreshPackGuidance, 350);
      });
    }

    if ($("btn-er-apply-suggestion")) {
      $("btn-er-apply-suggestion").addEventListener("click", function () {
        if (!state.packGuidance) return;
        setEmergencyPacks(state.packGuidance.suggested_packs, 0);
        refreshEmergencyAutoPreview();
      });
    }

    updateDescriptionCounter();
    updateLitersDisplay();
    bindNeedsFeatures();

    const erForm = $("form-emergency-detailed");
    if (erForm) {
      erForm.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const description = readEmergencyDescription();
        const patient = readPatientDetails();
        if (patient.error) {
          showToast(patient.error, "error");
          return;
        }
        if (description.length < 10) {
          showToast(
            "Please say why blood is needed and how it happened (at least 10 characters).",
            "error"
          );
          if ($("er-description")) $("er-description").focus();
          return;
        }

        const hosp = currentSuggestedHospital();
        const lat = hosp ? hosp.latitude : state.coords.latitude;
        const lon = hosp ? hosp.longitude : state.coords.longitude;

        try {
          const needs = neededByPayload();
          const res = await apiFetch("/api/platform/emergency-requests", {
            method: "POST",
            body: {
              units_needed: readEmergencyPacks(),
              hospital_id: hosp ? hosp.id : null,
              latitude: lat,
              longitude: lon,
              emergency_description: description,
              source_preference: $("er-source") ? $("er-source").value : "either",
              patient_name: patient.name,
              blood_group: patient.blood_group,
              patient_age: patient.age,
              patient_gender: patient.gender,
              ...needs,
            },
          });

          const created = res.request;
          state.activeEmergencyContext = {
            request_id: created.id,
            blood_group: created.blood_group,
            units_needed: created.units_needed,
            patient_age: created.patient_age,
            hospital_name: created.hospital_name,
            hospital_location: created.hospital_location,
            latitude: created.latitude,
            longitude: created.longitude,
            emergency_description: description,
          };

          const confCard = $("er-confirmation-card");
          if (confCard) confCard.classList.remove("hidden");
          if ($("er-proof-status")) $("er-proof-status").textContent = "";
          if ($("er-proof-file")) $("er-proof-file").value = "";
          $("er-created-code").textContent = created.request_code;
          $("er-confirmation-msg").textContent = res.confirmation_message;
          $("er-summary-preview").textContent = res.summary_text;

          showToast("Request " + created.request_code + " created!", "success");
          await loadMyRequestsTracker();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    }

    if ($("btn-after-submit-search-donors")) {
      $("btn-after-submit-search-donors").addEventListener("click", function () {
        if (state.activeEmergencyContext) {
          if ($("fd-blood-group")) {
            $("fd-blood-group").value = state.activeEmergencyContext.blood_group;
          }
          state.searchCenter = {
            latitude: state.activeEmergencyContext.latitude,
            longitude: state.activeEmergencyContext.longitude,
          };
        }
        state.selectedRadiusKm = 5;
        syncRadiusPillUI();
        navigateTo("find-donors");
      });
    }
  }

  /* ------------------------------------------------------------------------
     Needs: needed-by time, source preference, proof of need, recurring plans
     ------------------------------------------------------------------------ */
  function readPatientDetails() {
    const name = $("er-patient-name") ? $("er-patient-name").value.trim() : "";
    const bloodGroup = $("er-blood-group") ? $("er-blood-group").value : "";
    const ageRaw = $("er-patient-age") ? $("er-patient-age").value.trim() : "";
    const genderInput = document.querySelector('input[name="er-gender"]:checked');
    const age = ageRaw === "" ? NaN : Number(ageRaw);
    if (!bloodGroup) {
      return { error: "Choose the patient's blood group. It is never guessed." };
    }
    if (!Number.isInteger(age) || age < 0 || age > 120) {
      return { error: "Enter the patient's age (0 to 120)." };
    }
    if (!genderInput) {
      return { error: "Choose the patient's gender." };
    }
    return {
      name: name || null,
      blood_group: bloodGroup,
      age: age,
      gender: genderInput.value,
    };
  }

  /* Accessible replacements for the browser's confirm() and prompt() dialogs. */
  function askConfirm(options) {
    return new Promise(function (resolve) {
      const confirmBtn = document.createElement("button");
      confirmBtn.type = "button";
      confirmBtn.className = options.danger ? "btn btn-danger" : "btn btn-primary";
      confirmBtn.textContent = options.confirmLabel || "Confirm";
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn btn-outline";
      cancelBtn.textContent = "Keep as it is";
      const body = document.createElement("div");
      const text = document.createElement("p");
      text.className = "section-sub";
      text.textContent = options.message;
      const actions = document.createElement("div");
      actions.className = "modal-actions";
      actions.appendChild(cancelBtn);
      actions.appendChild(confirmBtn);
      body.appendChild(text);
      body.appendChild(actions);
      openModalNode(options.title, body);
      confirmBtn.addEventListener("click", function () { closeModal(); resolve(true); });
      cancelBtn.addEventListener("click", function () { closeModal(); resolve(false); });
      setTimeout(function () { confirmBtn.focus(); }, 0);
    });
  }

  function askReason(options) {
    return new Promise(function (resolve) {
      const body = document.createElement("div");
      const label = document.createElement("label");
      label.textContent = options.label;
      label.setAttribute("for", "modal-reason");
      const field = document.createElement("textarea");
      field.id = "modal-reason";
      field.rows = 3;
      field.maxLength = 300;
      field.placeholder = options.placeholder || "";
      const error = document.createElement("p");
      error.className = "field-error";
      error.setAttribute("role", "alert");
      const actions = document.createElement("div");
      actions.className = "modal-actions";
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn btn-outline";
      cancelBtn.textContent = "Cancel";
      const submitBtn = document.createElement("button");
      submitBtn.type = "button";
      submitBtn.className = "btn btn-danger";
      submitBtn.textContent = options.confirmLabel || "Submit";
      actions.appendChild(cancelBtn);
      actions.appendChild(submitBtn);
      body.appendChild(label);
      body.appendChild(field);
      body.appendChild(error);
      body.appendChild(actions);
      openModalNode(options.title, body);
      setTimeout(function () { field.focus(); }, 0);
      submitBtn.addEventListener("click", function () {
        const value = field.value.trim();
        if (!value) {
          error.textContent = "Please write a reason. It is shown to the hospital.";
          field.focus();
          return;
        }
        closeModal();
        resolve(value);
      });
      cancelBtn.addEventListener("click", function () { closeModal(); resolve(null); });
    });
  }

  function openModalNode(title, node) {
    const overlay = $("app-modal");
    if (!overlay) return;
    $("modal-title").textContent = title;
    const host = $("modal-body");
    host.innerHTML = "";
    host.appendChild(node);
    overlay.classList.remove("hidden");
  }

  function isoDateLocal(d) {
    const pad = function (n) { return String(n).padStart(2, "0"); };
    return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
  }

  function fmtWhen(iso) {
    try {
      return new Date(iso).toLocaleString("en-IN", {
        dateStyle: "medium",
        timeStyle: "short",
        timeZone: "Asia/Kolkata",
      });
    } catch (_err) {
      return String(iso || "");
    }
  }

  function neededByPayload() {
    const choice = $("er-needed-by") ? $("er-needed-by").value : "within-6h";
    if (choice === "within-6h") return {};
    let when = new Date();
    if (choice === "tomorrow") {
      when.setDate(when.getDate() + 1);
      when.setHours(9, 0, 0, 0);
    } else {
      const raw = $("er-needed-at") ? $("er-needed-at").value : "";
      if (!raw) throw new Error("Pick the date and time the blood is needed.");
      when = new Date(raw);
    }
    if (Number.isNaN(when.getTime()) || when.getTime() <= Date.now()) {
      throw new Error("The needed-by time must be in the future.");
    }
    return { required_at: when.toISOString() };
  }

  async function uploadEmergencyProof() {
    const ctx = state.activeEmergencyContext;
    const input = $("er-proof-file");
    if (!ctx || !ctx.request_id) {
      showToast("Submit the request first, then add its proof.", "error");
      return;
    }
    if (!input || !input.files || !input.files[0]) {
      showToast("Choose a PDF, JPG or PNG file first.", "error");
      return;
    }
    const form = new FormData();
    form.append("file", input.files[0]);
    try {
      const res = await apiFetch("/api/needs/requests/" + ctx.request_id + "/proof", {
        method: "POST",
        body: form,
      });
      $("er-proof-status").textContent =
        "Uploaded " + (res.proof_file_name || "file") + ". An administrator will review it.";
      showToast("Proof of need uploaded.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function prepareRecurringForm() {
    if ($("rp-start") && !$("rp-start").value) {
      const tomorrow = new Date();
      tomorrow.setDate(tomorrow.getDate() + 1);
      $("rp-start").value = isoDateLocal(tomorrow);
      $("rp-start").min = isoDateLocal(new Date());
    }
  }

  async function saveRecurringPlan(ev) {
    ev.preventDefault();
    const val = function (id) { return $(id) ? $(id).value : ""; };
    if (!val("rp-start")) {
      showToast("Choose the first session date.", "error");
      return;
    }
    const body = {
      patient_name: val("rp-patient").trim() || null,
      blood_group: val("rp-blood"),
      units_per_session: Number(val("rp-units")),
      frequency_days: Number(val("rp-frequency")),
      start_date: val("rp-start"),
      session_time: val("rp-time") || "09:00",
      urgency: val("rp-urgency"),
      source_preference: val("rp-source"),
      radius_km: Number(val("rp-radius") || 10),
      contact_phone: null,
      notes: val("rp-notes").trim() || null,
    };
    if (val("rp-duration") === "end") {
      body.end_date = val("rp-end") || null;
    } else {
      body.total_sessions = Number(val("rp-sessions"));
    }
    try {
      const plan = await apiFetch("/api/needs/plans", { method: "POST", body: body });
      showToast(
        "Plan saved. " + plan.sessions_created + " session(s) are scheduled now.",
        "success"
      );
      await loadRecurringPlans();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function loadRecurringPlans() {
    const box = $("recurring-plan-list");
    if (!box) return;
    box.innerHTML = '<p class="section-sub">Loading your plans...</p>';
    try {
      const plans = await apiFetch("/api/needs/plans");
      if (!plans.length) {
        box.innerHTML = '<p class="section-sub">No recurring plans yet.</p>';
        return;
      }
      box.innerHTML = plans.map(renderRecurringPlanCard).join("");
    } catch (err) {
      box.innerHTML = "";
      showToast(err.message, "error");
    }
  }

  function renderRecurringPlanCard(p) {
    const actions = [];
    if (p.status === "active") {
      actions.push(planButton(p.id, "paused", "Pause"));
    }
    if (p.status === "paused") {
      actions.push(planButton(p.id, "active", "Resume"));
    }
    if (p.status === "active" || p.status === "paused") {
      actions.push(planButton(p.id, "cancelled", "Cancel plan"));
    }
    const sessions = p.sessions
      .map(function (s) {
        return (
          "<li>Session " + escapeHtml(s.session_number) + ": " +
          escapeHtml(fmtWhen(s.required_at)) + " · " +
          escapeHtml(s.status) + " · " + escapeHtml(s.tracking_stage) + "</li>"
        );
      })
      .join("");
    return (
      '<div class="card" style="margin-bottom:0.8rem;">' +
      "<h3 style=\"margin:0 0 0.3rem;\">" + escapeHtml(p.patient_name || "Patient") + " · " +
      escapeHtml(p.blood_group) + " · " + escapeHtml(p.units_per_session) +
      " unit(s) every " + escapeHtml(p.frequency_days) + " day(s)</h3>" +
      '<p class="section-sub">' + escapeHtml(p.total_sessions) + " session(s) in total · " +
      escapeHtml(p.sessions_created) + " scheduled so far · Status: " + escapeHtml(p.status) + "</p>" +
      '<p class="section-sub">Next session: ' +
      (p.next_session_at ? escapeHtml(fmtWhen(p.next_session_at)) : "none") + "</p>" +
      "<ul>" + (sessions || "<li>No sessions yet. They appear about a week ahead.</li>") + "</ul>" +
      '<div style="display:flex;gap:0.5rem;flex-wrap:wrap;">' + actions.join("") + "</div>" +
      "</div>"
    );
  }

  function planButton(planId, status, label) {
    return (
      '<button type="button" class="btn btn-outline btn-sm" data-plan-id="' +
      escapeHtml(planId) + '" data-plan-action="' + escapeHtml(status) + '">' +
      escapeHtml(label) + "</button>"
    );
  }

  async function changeRecurringPlan(planId, status) {
    try {
      await apiFetch("/api/needs/plans/" + planId, { method: "PATCH", body: { status: status } });
      showToast("Plan updated.", "success");
      await loadRecurringPlans();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function loadProofReviews() {
    const box = $("proof-review-list");
    if (!box) return;
    const filter = $("pr-filter") ? $("pr-filter").value : "submitted";
    box.innerHTML = '<p class="section-sub">Loading...</p>';
    try {
      const items = await apiFetch("/api/needs/admin/proofs?proof_status=" + encodeURIComponent(filter));
      if (!items.length) {
        box.innerHTML = '<p class="section-sub">Nothing to show here.</p>';
        return;
      }
      box.innerHTML = items.map(renderProofItem).join("");
    } catch (err) {
      box.innerHTML = "";
      showToast(err.message, "error");
    }
  }

  function renderProofItem(item) {
    const reviewButtons =
      item.proof_status === "submitted"
        ? '<button type="button" class="btn btn-primary btn-sm" data-proof-action="verify" data-request-id="' +
          escapeHtml(item.request_id) + '">Verify</button>' +
          '<button type="button" class="btn btn-outline btn-sm" data-proof-action="reject" data-request-id="' +
          escapeHtml(item.request_id) + '">Reject</button>'
        : "";
    return (
      '<div class="card" style="margin-bottom:0.8rem;">' +
      "<strong>" + escapeHtml(item.request_code) + "</strong> · " +
      escapeHtml(item.hospital_name || "Hospital") + " · " + escapeHtml(item.blood_group) +
      " × " + escapeHtml(item.units_needed) +
      '<p class="section-sub">File: ' + escapeHtml(item.proof_file_name || "") +
      (item.proof_uploaded_at ? " · uploaded " + escapeHtml(fmtWhen(item.proof_uploaded_at)) : "") +
      " · Request: " + escapeHtml(item.request_status) + " (" + escapeHtml(item.tracking_stage) + ")</p>" +
      (item.proof_review_note ? '<p class="section-sub">Note: ' + escapeHtml(item.proof_review_note) + "</p>" : "") +
      '<div style="display:flex;gap:0.5rem;flex-wrap:wrap;">' +
      '<button type="button" class="btn btn-outline btn-sm" data-proof-action="view" data-request-id="' +
      escapeHtml(item.request_id) + '">View file</button>' + reviewButtons + "</div></div>"
    );
  }

  async function openProofFile(requestId) {
    try {
      const res = await fetch("/api/needs/requests/" + requestId + "/proof", {
        headers: { Authorization: "Bearer " + state.token },
      });
      if (!res.ok) throw new Error("Could not open the proof file.");
      const blob = await res.blob();
      window.open(URL.createObjectURL(blob), "_blank", "noopener");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function reviewProof(requestId, decision) {
    let note = null;
    if (decision === "reject") {
      note = await askReason({
        title: "Reject proof of need",
        label: "Why is this proof not accepted? The hospital will see this reason.",
        placeholder: "e.g. The document does not name the patient.",
        confirmLabel: "Reject and close request",
      });
      if (note === null) return;
    }
    try {
      await apiFetch("/api/needs/admin/requests/" + requestId + "/proof-review", {
        method: "POST",
        body: { decision: decision, note: note },
      });
      showToast(
        decision === "verify" ? "Proof verified." : "Proof rejected. The request is closed.",
        "success"
      );
      await loadProofReviews();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function bindNeedsFeatures() {
    ["er-patient-name", "er-blood-group", "er-patient-age"].forEach(function (id) {
      if ($(id)) {
        $(id).addEventListener("input", refreshEmergencyAutoPreview);
        $(id).addEventListener("change", refreshEmergencyAutoPreview);
      }
    });
    document.querySelectorAll('input[name="er-gender"]').forEach(function (el) {
      el.addEventListener("change", refreshEmergencyAutoPreview);
    });
    if ($("er-needed-by")) {
      $("er-needed-by").addEventListener("change", function () {
        $("er-needed-at").classList.toggle("hidden", this.value !== "later");
      });
    }
    if ($("btn-er-proof-upload")) {
      $("btn-er-proof-upload").addEventListener("click", uploadEmergencyProof);
    }
    if ($("rp-duration")) {
      $("rp-duration").addEventListener("change", function () {
        const endMode = this.value === "end";
        $("rp-sessions").classList.toggle("hidden", endMode);
        $("rp-end").classList.toggle("hidden", !endMode);
      });
    }
    if ($("form-recurring-plan")) {
      $("form-recurring-plan").addEventListener("submit", saveRecurringPlan);
    }
    if ($("recurring-plan-list")) {
      $("recurring-plan-list").addEventListener("click", function (ev) {
        const btn = ev.target.closest("[data-plan-action]");
        if (!btn) return;
        const status = btn.getAttribute("data-plan-action");
        const planId = btn.getAttribute("data-plan-id");
        if (status === "cancelled") {
          askConfirm({
            title: "Cancel this recurring need?",
            message: "Open sessions will be closed and donors will no longer be asked for them. This cannot be undone.",
            confirmLabel: "Cancel plan",
            danger: true,
          }).then(function (ok) {
            if (ok) changeRecurringPlan(planId, status);
          });
          return;
        }
        changeRecurringPlan(planId, status);
      });
    }
    if ($("pr-filter")) {
      $("pr-filter").addEventListener("change", loadProofReviews);
    }
    if ($("proof-review-list")) {
      $("proof-review-list").addEventListener("click", function (ev) {
        const btn = ev.target.closest("[data-proof-action]");
        if (!btn) return;
        const requestId = btn.getAttribute("data-request-id");
        const action = btn.getAttribute("data-proof-action");
        if (action === "view") openProofFile(requestId);
        else reviewProof(requestId, action);
      });
    }
  }

  async function loadMyRequestsTracker() {
    const listEl = $("my-requests-tracker-list");
    if (!listEl || !state.token) return;

    try {
      const items = await apiFetch("/api/platform/my-requests");
      state.myRequestsSnapshot = items;
      persistLaptopCache();

      if (!items.length) {
        listEl.innerHTML =
          '<div class="empty-box" style="padding:1.25rem;">' +
          "<p style='margin:0;'>You have not submitted any emergency requests yet.</p>" +
          "</div>";
        return;
      }

      listEl.innerHTML = items
        .map(function (req) {
          const isCancelled = req.tracking_stage === "Request Cancelled";
          const curIdx = TRACKING_STAGE_ORDER.indexOf(req.tracking_stage);

          const stepsHtml = TRACKING_STAGE_ORDER.map(function (stName, idx) {
            let cls = "tracker-step";
            if (!isCancelled) {
              if (idx < curIdx || req.tracking_stage === "Request Fulfilled") cls += " done";
              else if (idx === curIdx) cls += " active";
            }
            return (
              '<div class="' +
              cls +
              '">' +
              '  <div class="tracker-dot">' +
              (idx + 1) +
              "</div>" +
              '  <div class="tracker-label">' +
              escapeHtml(stName) +
              "</div>" +
              "</div>"
            );
          }).join("");

          const isOpen = req.status === "open";
          const actionControls = isOpen
            ? '<div style="display:flex;gap:0.45rem;flex-wrap:wrap;margin-top:0.65rem;">' +
              '  <button type="button" class="btn btn-primary btn-sm js-track-search" data-id="' +
              req.id +
              '" data-bg="' +
              escapeHtml(req.blood_group) +
              '" data-units="' +
              req.units_needed +
              '" data-age="' +
              (req.patient_age || "") +
              '" data-hosp="' +
              escapeHtml(req.hospital_name) +
              '" data-loc="' +
              escapeHtml(req.hospital_location) +
              '" data-lat="' +
              req.latitude +
              '" data-lon="' +
              req.longitude +
              '" data-desc="' +
              escapeHtml(req.emergency_description || "") +
              '">Search Donors</button>' +
              '  <button type="button" class="btn btn-outline btn-sm js-stage-upd" data-id="' +
              req.id +
              '" data-stage="Donation Coordinated">Mark Coordinated</button>' +
              '  <button type="button" class="btn btn-success btn-sm js-stage-upd" data-id="' +
              req.id +
              '" data-stage="Request Fulfilled">Mark Fulfilled</button>' +
              '  <button type="button" class="btn btn-outline btn-sm js-stage-upd" data-id="' +
              req.id +
              '" data-stage="Request Cancelled">Cancel</button>' +
              "</div>"
            : "";

          return (
            '<div class="donor-card" style="margin-bottom:0.9rem;">' +
            '  <div class="donor-card-top">' +
            "    <div>" +
            '      <span class="pill ' +
            (isCancelled ? "pill-unavailable" : "pill-stage") +
            '">' +
            escapeHtml(req.request_code) +
            " · " +
            escapeHtml(req.tracking_stage) +
            "</span>" +
            '      <h4 style="margin:0.4rem 0 0.1rem;">' +
            escapeHtml(req.hospital_name) +
            "</h4>" +
            '      <span style="font-size:0.79rem;color:var(--text-muted);">' +
            escapeHtml(req.emergency_description) +
            "</span>" +
            "    </div>" +
            '    <span class="blood-badge">' +
            escapeHtml(req.blood_group) +
            "</span>" +
            "  </div>" +
            '  <div class="tracker-steps">' +
            stepsHtml +
            "</div>" +
            actionControls +
            "</div>"
          );
        })
        .join("");

      const stageBtns = listEl.querySelectorAll(".js-stage-upd");
      for (let i = 0; i < stageBtns.length; i++) {
        stageBtns[i].addEventListener("click", async function () {
          const reqId = this.getAttribute("data-id");
          const stage = this.getAttribute("data-stage");
          try {
            await apiFetch("/api/platform/requests/" + reqId + "/tracking", {
              method: "PATCH",
              body: { tracking_stage: stage },
            });
            showToast("Updated status to: " + stage, "success");
            loadMyRequestsTracker();
          } catch (err) {
            showToast(err.message, "error");
          }
        });
      }

      const searchBtns = listEl.querySelectorAll(".js-track-search");
      for (let j = 0; j < searchBtns.length; j++) {
        searchBtns[j].addEventListener("click", function () {
          const b = this;
          state.activeEmergencyContext = {
            request_id: Number(b.getAttribute("data-id")),
            blood_group: b.getAttribute("data-bg"),
            units_needed: Number(b.getAttribute("data-units")) || 1,
            patient_age: b.getAttribute("data-age") ? Number(b.getAttribute("data-age")) : null,
            hospital_name: b.getAttribute("data-hosp"),
            hospital_location: b.getAttribute("data-loc"),
            latitude: Number(b.getAttribute("data-lat")) || state.coords.latitude,
            longitude: Number(b.getAttribute("data-lon")) || state.coords.longitude,
            emergency_description: b.getAttribute("data-desc") || "",
          };
          if ($("fd-blood-group")) {
            $("fd-blood-group").value = state.activeEmergencyContext.blood_group;
          }
          state.searchCenter = {
            latitude: state.activeEmergencyContext.latitude,
            longitude: state.activeEmergencyContext.longitude,
          };
          navigateTo("find-donors");
        });
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  /* ------------------------------------------------------------------------
     11. Find Blood Donors Nearby (5/10/20 km), WhatsApp & Leaflet Map
     ------------------------------------------------------------------------ */
  function syncRadiusPillUI() {
    const pills = document.querySelectorAll(".radius-pill");
    for (let i = 0; i < pills.length; i++) {
      const r = Number(pills[i].getAttribute("data-radius"));
      pills[i].className =
        r === state.selectedRadiusKm
          ? "btn btn-primary btn-sm radius-pill"
          : "btn btn-outline btn-sm radius-pill";
    }
  }

  function bindFindDonorsControls() {
    const pills = document.querySelectorAll(".radius-pill");
    for (let i = 0; i < pills.length; i++) {
      pills[i].addEventListener("click", function () {
        state.selectedRadiusKm = Number(this.getAttribute("data-radius")) || 5;
        syncRadiusPillUI();
        loadFindDonorsAndMap();
      });
    }

    if ($("fd-blood-group")) {
      $("fd-blood-group").addEventListener("change", loadFindDonorsAndMap);
    }
    if ($("btn-fd-run")) {
      $("btn-fd-run").addEventListener("click", loadFindDonorsAndMap);
    }
    if ($("btn-fd-gps")) {
      $("btn-fd-gps").addEventListener("click", async function () {
        state.searchCenter = null;
        await requestBrowserGeolocation(false);
        showToast("Searching around your browser location.", "success");
        loadFindDonorsAndMap();
        loadHospitalsDirectory();
      });
    }
    if ($("btn-hosp-search")) {
      $("btn-hosp-search").addEventListener("click", loadHospitalsDirectory);
    }
    if ($("hosp-search-input")) {
      $("hosp-search-input").addEventListener("keydown", function (ev) {
        if (ev.key === "Enter") {
          ev.preventDefault();
          loadHospitalsDirectory();
        }
      });
    }
  }

  async function loadFindDonorsAndMap() {
    const bg = $("fd-blood-group") ? $("fd-blood-group").value : "O+";
    const centre = state.searchCenter || state.coords;
    const lat = centre.latitude;
    const lon = centre.longitude;
    const radius = state.selectedRadiusKm;
    syncRadiusPillUI();

    try {
      const [donorData, hospitals] = await Promise.all([
        apiFetch(
          "/api/platform/find-donors?blood_group=" +
            encodeURIComponent(bg) +
            "&latitude=" +
            encodeURIComponent(lat) +
            "&longitude=" +
            encodeURIComponent(lon) +
            "&radius_km=" +
            encodeURIComponent(radius)
        ),
        apiFetch(
          "/api/platform/hospitals?latitude=" +
            encodeURIComponent(lat) +
            "&longitude=" +
            encodeURIComponent(lon)
        ),
      ]);

      state.hospitalsCache = hospitals || [];
      $("fd-results-title").textContent =
        "Matching Donors (" + donorData.available_count + " available within " + radius + " km)";
      $("fd-compat-label").textContent =
        "Compatible: " + (donorData.compatible_groups || []).join(", ");

      renderPrivacySafeDonorCards(donorData.donors || [], bg);
      renderLeafletMap(lat, lon, radius, donorData.donors || [], state.hospitalsCache);
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  let activeEtaInterval = null;
  let activeRouteLine = null;

  function formatDurationMMSS(totalSec) {
    const s = Math.max(0, Math.floor(totalSec));
    const mins = Math.floor(s / 60);
    const secs = s % 60;
    return String(mins).padStart(2, "0") + ":" + String(secs).padStart(2, "0");
  }

  function startLiveEtaCountdown(donorObj) {
    const banner = $("active-eta-timer-banner");
    if (!banner || !donorObj) return;
    if (activeEtaInterval) clearInterval(activeEtaInterval);

    let remainingSec = Number(donorObj.estimated_seconds) || (donorObj.estimated_minutes || 8) * 60;
    banner.classList.remove("hidden");

    function renderBanner() {
      banner.innerHTML =
        '<div style="display:flex;align-items:center;justify-content:space-between;gap:0.8rem;flex-wrap:wrap;">' +
        "  <div>" +
        '    <strong style="color:var(--primary);display:block;">Live Route &amp; Traffic ETA to ' +
        escapeHtml(donorObj.display_name) +
        " (" +
        escapeHtml(donorObj.blood_group) +
        ")</strong>" +
        '    <span style="font-size:0.83rem;color:var(--text-muted);">Road distance: ' +
        donorObj.road_distance_km +
        " km · Area condition: <strong>" +
        escapeHtml(donorObj.traffic_status) +
        "</strong></span>" +
        "  </div>" +
        '  <div style="display:flex;align-items:center;gap:0.65rem;">' +
        '    <span class="eta-live-clock" style="font-size:1.25rem;">' +
        formatDurationMMSS(remainingSec) +
        "</span>" +
        '    <button id="btn-stop-eta-timer" type="button" class="btn btn-outline btn-sm">Stop Timer</button>' +
        "  </div>" +
        "</div>";

      const stopBtn = $("btn-stop-eta-timer");
      if (stopBtn) {
        stopBtn.addEventListener("click", function () {
          if (activeEtaInterval) clearInterval(activeEtaInterval);
          if (activeRouteLine && state.leafletLayerGroup) {
            state.leafletLayerGroup.removeLayer(activeRouteLine);
            activeRouteLine = null;
          }
          banner.classList.add("hidden");
        });
      }
    }

    renderBanner();
    activeEtaInterval = setInterval(function () {
      if (remainingSec > 0) {
        remainingSec -= 1;
        renderBanner();
      } else {
        clearInterval(activeEtaInterval);
      }
    }, 1000);

    // Draw dashed route line on Leaflet map between user and donor neighborhood
    if (state.leafletMap && state.leafletLayerGroup && typeof window.L !== "undefined") {
      if (activeRouteLine) {
        state.leafletLayerGroup.removeLayer(activeRouteLine);
      }
      activeRouteLine = window.L.polyline(
        [
          [state.coords.latitude, state.coords.longitude],
          [donorObj.approx_latitude, donorObj.approx_longitude],
        ],
        { color: "#C62828", weight: 3.5, dashArray: "8 6" }
      ).addTo(state.leafletLayerGroup);
      try {
        state.leafletMap.fitBounds(activeRouteLine.getBounds(), { padding: [36, 36] });
      } catch (_e) {
        /* ignore */
      }
    }
  }

  function openDonorReviewModal(donorObj) {
    if (!state.token) {
      showToast("Sign in first to review a donor.", "error");
      navigateTo("auth");
      return;
    }
    const natures = [
      "Kind & Calm",
      "Sarcastic but Helpful",
      "Annoyed if Called Late, Still Helps",
      "Rude on Phone, Punctual at Hospital",
      "Cheerful & Supportive",
      "Direct & No-Nonsense",
      "Quiet & Dependable",
    ];
    const optsHtml = natures
      .map(function (n) {
        return (
          '<option value="' +
          escapeHtml(n) +
          '"' +
          (donorObj.donor_nature === n ? " selected" : "") +
          ">" +
          escapeHtml(n) +
          "</option>"
        );
      })
      .join("");

    openModal(
      "Rate & Review " + donorObj.display_name,
      '<form id="form-donor-review">' +
        '  <div class="form-row">' +
        '    <div class="form-group">' +
        '      <label for="rev-rating">Availability Rating (1.0 – 5.0)</label>' +
        '      <input id="rev-rating" type="number" step="0.1" min="1" max="5" required value="' +
        (donorObj.availability_rating || 4.8) +
        '" />' +
        "    </div>" +
        '    <div class="form-group">' +
        '      <label for="rev-nature">Donor Nature</label>' +
        '      <select id="rev-nature">' +
        optsHtml +
        "</select>" +
        "    </div>" +
        "  </div>" +
        '  <div class="form-group">' +
        '    <label for="rev-text">Your Review</label>' +
        '    <textarea id="rev-text" required minlength="4">' +
        escapeHtml(donorObj.donor_review || "") +
        "</textarea>" +
        "  </div>" +
        '  <button type="submit" class="btn btn-primary btn-block">Save Donor Review</button>' +
        "</form>"
    );

    const form = $("form-donor-review");
    if (form) {
      form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        try {
          await apiFetch("/api/platform/donors/" + donorObj.donor_id + "/review", {
            method: "POST",
            body: {
              availability_rating: Number($("rev-rating").value),
              donor_nature: $("rev-nature").value,
              donor_review: $("rev-text").value.trim(),
            },
          });
          closeModal();
          showToast("Review saved for " + donorObj.display_name + ".", "success");
          loadFindDonorsAndMap();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    }
  }

  function renderPrivacySafeDonorCards(donors, requestedBloodGroup) {
    const wrap = $("fd-donor-cards");
    if (!wrap) return;

    if (!donors.length) {
      const nextRadius = state.selectedRadiusKm === 5 ? 10 : 20;
      wrap.innerHTML =
        '<div class="empty-box">' +
        "  <h3>No Compatible Donors Found Within " +
        state.selectedRadiusKm +
        " km</h3>" +
        "  <p>Try expanding the search radius to " +
        nextRadius +
        " km or loading demo donors near your location from the menu.</p>" +
        (state.selectedRadiusKm < 20
          ? '  <button id="btn-expand-radius-inline" type="button" class="btn btn-primary btn-sm">Expand Search to ' +
            nextRadius +
            " km</button>"
          : "") +
        "</div>";

      const expBtn = $("btn-expand-radius-inline");
      if (expBtn) {
        expBtn.addEventListener("click", function () {
          state.selectedRadiusKm = nextRadius;
          syncRadiusPillUI();
          loadFindDonorsAndMap();
        });
      }
      return;
    }

    const donorsById = {};
    for (let k = 0; k < donors.length; k++) {
      donorsById[donors[k].donor_id] = donors[k];
    }

    wrap.innerHTML = donors
      .map(function (d) {
        const availClass = d.available ? "pill-available" : "pill-unavailable";
        const verifiedHtml = d.verified_donor
          ? '<span class="pill pill-verified">Verified</span>'
          : "";
        const lastDonHtml = d.last_donation_date
          ? "Last donated: " + escapeHtml(formatDateShort(d.last_donation_date))
          : "First-time / Ready";

        const waButton = d.can_contact_whatsapp
          ? '<button type="button" class="btn btn-whatsapp btn-sm js-contact-wa" data-donor-id="' +
            d.donor_id +
            '" data-bg="' +
            escapeHtml(requestedBloodGroup) +
            '">' +
            '<svg class="svg-icon sm" viewBox="0 0 24 24"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"></path></svg>' +
            "<span>Send Need (WhatsApp)</span></button>"
          : '<span class="form-hint">Donor in cooldown / offline</span>';

        return (
          '<article class="donor-card">' +
          '  <div class="donor-card-top">' +
          "    <div>" +
          '      <h4 style="margin:0 0 0.25rem;font-size:1.04rem;">' +
          escapeHtml(d.display_name) +
          "</h4>" +
          '      <div class="donor-meta-list">' +
          '        <span class="pill ' +
          availClass +
          '">' +
          escapeHtml(d.availability_label) +
          "</span>" +
          verifiedHtml +
          '        <span class="donor-nature-pill">Nature: ' +
          escapeHtml(d.donor_nature) +
          "</span>" +
          "      </div>" +
          "    </div>" +
          '    <span class="blood-badge">' +
          escapeHtml(d.blood_group) +
          "</span>" +
          "  </div>" +
          '  <p style="margin:0.15rem 0;font-size:0.83rem;color:var(--text-muted);">' +
          escapeHtml(d.description) +
          "</p>" +
          '  <div class="donor-stats-strip">' +
          '    <div class="donor-mini-stat"><strong>' +
          d.packs_donated +
          " packs</strong><span>Donated</span></div>" +
          '    <div class="donor-mini-stat"><strong>' +
          Number(d.liters_provided).toFixed(2) +
          " L</strong><span>Blood Provided</span></div>" +
          '    <div class="donor-mini-stat"><strong>' +
          Number(d.availability_rating).toFixed(1) +
          " / 5.0</strong><span>Availability Rating</span></div>" +
          "  </div>" +
          '  <div class="traffic-eta-bar">' +
          "    <span><strong>" +
          d.road_distance_km +
          " km road</strong> · " +
          escapeHtml(d.traffic_status) +
          "</span>" +
          '    <span class="eta-live-clock">Est. ' +
          d.estimated_minutes +
          " min to reach</span>" +
          "  </div>" +
          '  <div class="donor-review-box">“' +
          escapeHtml(d.donor_review) +
          "”</div>" +
          '  <div style="display:flex;align-items:center;justify-content:space-between;gap:0.45rem;flex-wrap:wrap;margin-top:0.15rem;">' +
          '    <span style="font-size:0.76rem;color:var(--text-soft);">' +
          lastDonHtml +
          "</span>" +
          '    <div style="display:flex;gap:0.4rem;flex-wrap:wrap;">' +
          '      <button type="button" class="btn btn-outline btn-sm js-start-eta" data-donor-id="' +
          d.donor_id +
          '">Route Timer</button>' +
          '      <button type="button" class="btn btn-outline btn-sm js-review-donor" data-donor-id="' +
          d.donor_id +
          '">Review</button>' +
          waButton +
          "    </div>" +
          "  </div>" +
          "</article>"
        );
      })
      .join("");

    const etaBtns = wrap.querySelectorAll(".js-start-eta");
    for (let eIdx = 0; eIdx < etaBtns.length; eIdx++) {
      etaBtns[eIdx].addEventListener("click", function () {
        const dObj = donorsById[Number(this.getAttribute("data-donor-id"))];
        if (dObj) startLiveEtaCountdown(dObj);
      });
    }

    const revBtns = wrap.querySelectorAll(".js-review-donor");
    for (let rIdx = 0; rIdx < revBtns.length; rIdx++) {
      revBtns[rIdx].addEventListener("click", function () {
        const dObj = donorsById[Number(this.getAttribute("data-donor-id"))];
        if (dObj) openDonorReviewModal(dObj);
      });
    }

    const waBtns = wrap.querySelectorAll(".js-contact-wa");
    for (let i = 0; i < waBtns.length; i++) {
      waBtns[i].addEventListener("click", async function () {
        if (!state.token) {
          showToast("Please sign in first to send an emergency request.", "error");
          navigateTo("auth");
          return;
        }
        const donorId = Number(this.getAttribute("data-donor-id"));
        const dObj = donorsById[donorId];
        const bg = this.getAttribute("data-bg") || "O+";
        const ctx = state.activeEmergencyContext || {};
        const nearestHosp = state.hospitalsCache[0];
        const reasonText = String(ctx.emergency_description || "").trim();
        if (!ctx.request_id || reasonText.length < 10) {
          showToast(
            "First fill in why blood is needed and how it happened on the Request Blood page. The donor receives it in the message.",
            "error"
          );
          navigateTo("request-blood");
          return;
        }

        // Open tab synchronously inside user click gesture so browsers do not block WhatsApp
        let waWin = null;
        try {
          waWin = window.open("about:blank", "_blank");
          if (waWin) waWin.opener = null;
        } catch (_e) {
          waWin = null;
        }

        try {
          const res = await apiFetch("/api/platform/contact-whatsapp", {
            method: "POST",
            body: {
              donor_id: donorId,
              request_id: ctx.request_id || null,
              blood_group: ctx.blood_group || bg,
              units_needed: ctx.units_needed || 2,
              patient_age:
                ctx.patient_age != null
                  ? ctx.patient_age
                  : state.user && state.user.age
                  ? state.user.age
                  : null,
              hospital_name:
                ctx.hospital_name ||
                (nearestHosp ? nearestHosp.name : "Suggested Regional Hospital"),
              hospital_location:
                ctx.hospital_location ||
                (nearestHosp ? nearestHosp.address : (state.user && state.user.city) || "India"),
              latitude: ctx.latitude != null ? ctx.latitude : state.coords.latitude,
              longitude: ctx.longitude != null ? ctx.longitude : state.coords.longitude,
              emergency_description: reasonText,
            },
          });

          if (res.request_id) {
            localStorage.setItem(ACTIVE_SESSION_REQ_KEY, String(res.request_id));
          }
          if (dObj) {
            startLiveEtaCountdown(dObj);
          }

          const donorName = escapeHtml(res.donor_display_name);
          const messagePreview = '<pre class="summary-pre">' + escapeHtml(res.prefilled_message) + "</pre>";

          if (res.delivery === "sent") {
            // Buttons were delivered inside WhatsApp, so the donor never needs to open the website.
            if (waWin && !waWin.closed) waWin.close();
            openModal(
              "Accept / Reject Sent",
              '<div class="delivery-status delivery-status-sent">' +
                '<span class="delivery-dot" aria-hidden="true"></span>' +
                "<span>Delivered to <strong>" + donorName + "</strong> on WhatsApp.</span>" +
                "</div>" +
                '<p class="section-sub" style="margin:0.75rem 0 0.65rem;">The donor sees Accept and Reject buttons in the chat. Their tap updates this request automatically.</p>' +
                messagePreview
            );
          } else {
            // Automatic delivery is unavailable, so offer a plain chat link with no buttons or site links.
            if (waWin && !waWin.closed && res.whatsapp_url) {
              waWin.location.href = res.whatsapp_url;
            } else if (waWin && !waWin.closed) {
              waWin.close();
            }
            openModal(
              "Emergency Need Ready for " + res.donor_display_name,
              '<div class="delivery-status delivery-status-manual">' +
                '<span class="delivery-dot" aria-hidden="true"></span>' +
                "<span>" + escapeHtml(res.delivery_note || "Send this message on WhatsApp.") + "</span>" +
                "</div>" +
                '<p class="section-sub" style="margin:0.75rem 0 0.65rem;">Message to send to <strong>' + donorName + "</strong>:</p>" +
                messagePreview +
                '<div class="form-row">' +
                '  <a href="' + escapeHtml(res.whatsapp_url || "#") +
                '" target="_blank" rel="noopener noreferrer" class="btn btn-whatsapp btn-block">Open WhatsApp Chat</a>' +
                "</div>"
            );
          }
        } catch (err) {
          if (waWin && !waWin.closed) {
            try {
              waWin.close();
            } catch (_c) {
              /* ignore */
            }
          }
          showToast(err.message, "error");
        }
      });
    }
  }

  function renderLeafletMap(centerLat, centerLon, radiusKm, donors, hospitals) {
    const mapEl = $("find-donors-map");
    if (!mapEl || typeof window.L === "undefined") return;

    const L = window.L;
    if (!state.leafletMap) {
      state.leafletMap = L.map(mapEl).setView([centerLat, centerLon], 13);
      L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 18,
        attribution: "&copy; OpenStreetMap contributors",
      }).addTo(state.leafletMap);
      state.leafletLayerGroup = L.layerGroup().addTo(state.leafletMap);
    }

    setTimeout(function () {
      if (state.leafletMap) state.leafletMap.invalidateSize();
    }, 120);

    state.leafletLayerGroup.clearLayers();

    const circle = L.circle([centerLat, centerLon], {
      radius: radiusKm * 1000,
      color: "#C62828",
      weight: 2,
      fillColor: "#FADADD",
      fillOpacity: 0.25,
    }).addTo(state.leafletLayerGroup);

    L.circleMarker([centerLat, centerLon], {
      radius: 8,
      color: "#FFFFFF",
      weight: 2,
      fillColor: "#1E293B",
      fillOpacity: 1,
    })
      .bindPopup("<strong>Emergency Search Center</strong><br/>Radius: " + radiusKm + " km")
      .addTo(state.leafletLayerGroup);

    for (let i = 0; i < donors.length; i++) {
      const d = donors[i];
      L.circleMarker([d.approx_latitude, d.approx_longitude], {
        radius: 8,
        color: "#FFFFFF",
        weight: 2,
        fillColor: d.available ? "#C62828" : "#9CA3AF",
        fillOpacity: 0.92,
      })
        .bindPopup(
          "<strong>" +
            escapeHtml(d.display_name) +
            " (" +
            escapeHtml(d.blood_group) +
            ")</strong><br/>" +
            escapeHtml(d.availability_label) +
            " · Approx. " +
            d.approximate_distance_km +
            " km<br/><em>Approximate neighborhood pin for privacy</em>"
        )
        .addTo(state.leafletLayerGroup);
    }

    for (let hIdx = 0; hIdx < hospitals.length; hIdx++) {
      const h = hospitals[hIdx];
      if (h.distance_km > 25) continue;
      L.circleMarker([h.latitude, h.longitude], {
        radius: 7,
        color: "#FFFFFF",
        weight: 2,
        fillColor: "#2E7D32",
        fillOpacity: 0.95,
      })
        .bindPopup(
          "<strong>Suggested Facility: " +
            escapeHtml(h.name) +
            "</strong><br/>" +
            escapeHtml(h.address) +
            "<br/>" +
            h.distance_km +
            " km away"
        )
        .addTo(state.leafletLayerGroup);
    }

    try {
      state.leafletMap.fitBounds(circle.getBounds(), { padding: [18, 18] });
    } catch (_e) {
      state.leafletMap.setView([centerLat, centerLon], 12);
    }
  }

  async function loadHospitalsDirectory() {
    const grid = $("hospitals-directory-grid");
    if (!grid) return;
    const qVal = $("hosp-search-input") ? $("hosp-search-input").value.trim() : "";

    try {
      const centre = state.searchCenter || state.coords;
      const url =
        "/api/platform/hospitals?latitude=" +
        encodeURIComponent(centre.latitude) +
        "&longitude=" +
        encodeURIComponent(centre.longitude) +
        (qVal ? "&q=" + encodeURIComponent(qVal) : "");
      const hospitals = await apiFetch(url);

      if (!hospitals.length) {
        grid.innerHTML =
          '<div class="empty-box" style="grid-column:1 / -1;"><p style="margin:0;">No matching hospitals or blood banks found.</p></div>';
        return;
      }

      grid.innerHTML = hospitals
        .map(function (h, idx) {
          return (
            '<div class="donor-card">' +
            '  <div style="display:flex;justify-content:space-between;gap:0.5rem;align-items:flex-start;">' +
            '    <h4 style="margin:0;font-size:0.98rem;">' +
            escapeHtml(h.name) +
            "</h4>" +
            '    <span class="pill ' +
            (idx === 0 ? "pill-available" : "pill-stage") +
            '">' +
            (idx === 0 ? "Top Suggestion" : h.verified ? "Verified" : "Listed") +
            "</span>" +
            "  </div>" +
            '  <p style="margin:0;font-size:0.83rem;color:var(--text-muted);">' +
            escapeHtml(h.address) +
            "</p>" +
            '  <div class="donor-meta-list">' +
            "    <span>" +
            h.distance_km +
            " km away</span>" +
            (h.contact_phone ? "<span>Tel: " + escapeHtml(h.contact_phone) + "</span>" : "") +
            "  </div>" +
            '  <a href="' +
            escapeHtml(h.directions_url) +
            '" target="_blank" rel="noopener noreferrer" class="btn btn-outline btn-sm">Get Directions</a>' +
            "</div>"
          );
        })
        .join("");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  /* ------------------------------------------------------------------------
     12. Donate Your Blood & Donor Dashboard (One-Tap Activation + Animated Counts)
     ------------------------------------------------------------------------ */
  function switchDonorTab(subTab) {
    const tabs = {
      dashboard: ["tab-donor-dashboard", "subview-donor-dashboard"],
      register: ["tab-donor-register", "subview-donor-register"],
      checklist: ["tab-donor-checklist", "subview-donor-checklist"],
    };
    Object.keys(tabs).forEach(function (key) {
      const isActive = key === subTab;
      const tabEl = $(tabs[key][0]);
      const viewEl = $(tabs[key][1]);
      if (tabEl) tabEl.className = isActive ? "btn btn-primary btn-sm" : "btn btn-outline btn-sm";
      if (viewEl) viewEl.classList.toggle("hidden", !isActive);
    });
    if (subTab !== "checklist") renderSavedIdentityStrip("ds-saved-profile-strip");
  }

  /* Donation checklist: ticks are kept on this device only, never sent to the server. */
  const CHECKLIST_STORAGE_KEY = "redobin_donor_checklist";

  function readChecklistTicks() {
    try {
      const parsed = JSON.parse(localStorage.getItem(CHECKLIST_STORAGE_KEY) || "[]");
      return Array.isArray(parsed) ? parsed : [];
    } catch (_e) {
      return [];
    }
  }

  function renderChecklistProgress() {
    const boxes = document.querySelectorAll("#subview-donor-checklist input[data-check]");
    const total = boxes.length;
    let done = 0;
    for (let i = 0; i < boxes.length; i++) {
      if (boxes[i].checked) done++;
    }
    const text = $("checklist-progress-text");
    if (text) text.textContent = done + " of " + total + " ready";
    const bar = $("checklist-progress-bar");
    if (bar) bar.style.width = (total ? Math.round((done / total) * 100) : 0) + "%";
  }

  function bindDonationChecklist() {
    const boxes = document.querySelectorAll("#subview-donor-checklist input[data-check]");
    if (!boxes.length) return;
    const saved = readChecklistTicks();
    for (let i = 0; i < boxes.length; i++) {
      boxes[i].checked = saved.indexOf(boxes[i].getAttribute("data-check")) !== -1;
      boxes[i].addEventListener("change", function () {
        const ticked = [];
        const all = document.querySelectorAll("#subview-donor-checklist input[data-check]");
        for (let j = 0; j < all.length; j++) {
          if (all[j].checked) ticked.push(all[j].getAttribute("data-check"));
        }
        try {
          localStorage.setItem(CHECKLIST_STORAGE_KEY, JSON.stringify(ticked));
        } catch (_e) {
          /* storage unavailable: the ticks still work for this visit */
        }
        renderChecklistProgress();
      });
    }
    renderChecklistProgress();

    if ($("btn-checklist-reset")) {
      $("btn-checklist-reset").addEventListener("click", function () {
        for (let j = 0; j < boxes.length; j++) boxes[j].checked = false;
        try {
          localStorage.removeItem(CHECKLIST_STORAGE_KEY);
        } catch (_e) {
          /* ignore */
        }
        renderChecklistProgress();
      });
    }
    if ($("btn-checklist-to-eligibility")) {
      $("btn-checklist-to-eligibility").addEventListener("click", function () {
        switchDonorTab("dashboard");
        loadDonorDashboard();
      });
    }
  }

  async function loadDonorDashboard() {
    if (!state.token) return;
    switchDonorTab("dashboard");
    if ($("ds-lat")) $("ds-lat").value = state.coords.latitude;
    if ($("ds-lon")) $("ds-lon").value = state.coords.longitude;

    try {
      const data = await apiFetch("/api/platform/donor-dashboard");
      state.donorDashboardCache = data;
      persistLaptopCache();

      if (!data.registered) {
        $("donor-dash-unregistered").classList.remove("hidden");
        $("donor-dash-content").classList.add("hidden");
        return;
      }

      $("donor-dash-unregistered").classList.add("hidden");
      $("donor-dash-content").classList.remove("hidden");

      const pf = data.profile;
      if ($("ds-last-don")) $("ds-last-don").value = pf.last_donation_date || "";
      if ($("ds-lat")) $("ds-lat").value = pf.latitude;
      if ($("ds-lon")) $("ds-lon").value = pf.longitude;
      if ($("ds-available")) $("ds-available").checked = Boolean(pf.available);
      if ($("ds-consent")) $("ds-consent").checked = Boolean(pf.contact_consent);

      $("dd-blood-group").textContent = pf.blood_group;
      $("dd-name").textContent = pf.full_name;
      const gText = pf.gender === "female" ? "Female" : "Male";
      $("dd-meta").textContent =
        pf.city +
        " · " +
        pf.age +
        " yrs · " +
        gText +
        (pf.last_donation_date ? " · Last donated " + formatDateShort(pf.last_donation_date) : "");

      animateStatCounter($("dd-times-contacted"), pf.times_contacted || 0);
      animateStatCounter($("dd-verified-count"), pf.verified_donations_count || 0);

      $("dd-elig-note").textContent = pf.eligible_preliminary
        ? "Preliminarily eligible (subject to hospital screening)"
        : "Cooldown until " + (pf.next_eligible_date || "medical clearance");

      const availBtn = $("btn-dd-toggle-avail");
      if (availBtn) {
        availBtn.textContent = pf.available
          ? "Status: Available (Click to Pause)"
          : "Status: Paused (Click to Activate)";
        availBtn.className = pf.available ? "btn btn-success btn-sm" : "btn btn-outline btn-sm";
      }

      const badgesGrid = $("dd-badges-grid");
      if (badgesGrid) {
        badgesGrid.innerHTML = (data.badges || [])
          .map(function (b) {
            return (
              '<div class="badge-tile ' +
              (b.earned ? "earned" : "locked") +
              '">' +
              '  <svg class="svg-icon" style="color:' +
              (b.earned ? "var(--success)" : "var(--text-soft)") +
              ';margin-bottom:0.35rem;" viewBox="0 0 24 24">' +
              '    <circle cx="12" cy="8" r="6"></circle><path d="M15.477 12.89L17 22l-5-3-5 3 1.523-9.11"></path>' +
              "  </svg>" +
              '  <strong style="display:block;font-size:0.88rem;">' +
              escapeHtml(b.title) +
              "</strong>" +
              '  <span style="font-size:0.75rem;color:var(--text-muted);">' +
              escapeHtml(b.description) +
              "</span>" +
              "</div>"
            );
          })
          .join("");
      }

      const nearBox = $("dd-nearby-requests");
      if (nearBox) {
        const reqs = data.nearby_requests || [];
        if (!reqs.length) {
          nearBox.innerHTML =
            '<p class="section-sub">No open compatible emergency requests within 20 km right now.</p>';
        } else {
          nearBox.innerHTML = reqs
            .map(function (r) {
              const statusTag =
                r.my_response_status === "accepted"
                  ? '<span class="pill pill-available">You Accepted</span>'
                  : r.my_response_status === "declined"
                  ? '<span class="pill pill-unavailable">Declined</span>'
                  : '<button type="button" class="btn btn-success btn-sm js-dd-resp" data-id="' +
                    r.id +
                    '" data-act="accept">Accept</button>' +
                    '<button type="button" class="btn btn-outline btn-sm js-dd-resp" data-id="' +
                    r.id +
                    '" data-act="decline">Decline</button>';

              return (
                '<div class="donor-card" style="padding:0.9rem;">' +
                '  <div style="display:flex;justify-content:space-between;align-items:center;">' +
                "    <strong>" +
                escapeHtml(r.hospital_name) +
                " (" +
                r.distance_km +
                " km)</strong>" +
                '    <span class="blood-badge">' +
                escapeHtml(r.blood_group) +
                "</span>" +
                "  </div>" +
                '  <span style="font-size:0.82rem;color:var(--text-muted);">' +
                escapeHtml(r.emergency_description) +
                "</span>" +
                '  <div style="display:flex;gap:0.45rem;flex-wrap:wrap;">' +
                statusTag +
                "  </div>" +
                "</div>"
              );
            })
            .join("");

          const respBtns = nearBox.querySelectorAll(".js-dd-resp");
          for (let i = 0; i < respBtns.length; i++) {
            respBtns[i].addEventListener("click", async function () {
              const reqId = this.getAttribute("data-id");
              const act = this.getAttribute("data-act");
              try {
                await apiFetch(
                  "/api/platform/donor-respond/" + reqId + "?action=" + encodeURIComponent(act),
                  { method: "POST" }
                );
                showToast(
                  act === "accept"
                    ? "Thank you! The requester has been notified."
                    : "Response recorded.",
                  "success"
                );
                loadDonorDashboard();
              } catch (err) {
                showToast(err.message, "error");
              }
            });
          }
        }
      }

      const histBox = $("dd-history-list");
      if (histBox) {
        const hist = data.history || [];
        if (!hist.length) {
          histBox.innerHTML =
            '<p class="section-sub">Verified hospital donations will be recorded here once fulfilled.</p>';
        } else {
          histBox.innerHTML = hist
            .map(function (h) {
              return (
                '<div style="padding:0.75rem;border:1px solid var(--border);border-radius:var(--radius-md);display:flex;justify-content:space-between;align-items:center;">' +
                "  <div>" +
                "    <strong style='display:block;font-size:0.88rem;'>" +
                escapeHtml(h.hospital_name) +
                "</strong>" +
                "    <span style='font-size:0.76rem;color:var(--text-soft);'>" +
                escapeHtml(formatDateShort(h.donated_on)) +
                " · " +
                h.units_donated +
                " pack(s)</span>" +
                "  </div>" +
                '  <span class="pill pill-available">Verified</span>' +
                "</div>"
              );
            })
            .join("");
        }
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  function bindDonorSectionControls() {
    if ($("tab-donor-dashboard")) {
      $("tab-donor-dashboard").addEventListener("click", loadDonorDashboard);
    }
    if ($("tab-donor-register")) {
      $("tab-donor-register").addEventListener("click", function () {
        switchDonorTab("register");
      });
    }
    if ($("tab-donor-checklist")) {
      $("tab-donor-checklist").addEventListener("click", function () {
        switchDonorTab("checklist");
      });
    }
    if ($("btn-jump-donor-reg")) {
      $("btn-jump-donor-reg").addEventListener("click", function () {
        switchDonorTab("register");
      });
    }
    if ($("btn-dd-edit")) {
      $("btn-dd-edit").addEventListener("click", function () {
        switchDonorTab("register");
      });
    }

    if ($("btn-ds-gps")) {
      $("btn-ds-gps").addEventListener("click", async function () {
        const res = await requestBrowserGeolocation(false);
        $("ds-lat").value = res.coords.latitude;
        $("ds-lon").value = res.coords.longitude;
        showToast("Approximate donor coordinates updated.", "success");
      });
    }

    if ($("btn-dd-toggle-avail")) {
      $("btn-dd-toggle-avail").addEventListener("click", async function () {
        if (!state.donorDashboardCache || !state.donorDashboardCache.profile) return;
        const pf = state.donorDashboardCache.profile;
        try {
          await apiFetch("/api/platform/donor-register", {
            method: "POST",
            body: {
              latitude: pf.latitude,
              longitude: pf.longitude,
              last_donation_date: pf.last_donation_date || null,
              available: !pf.available,
              contact_consent: pf.contact_consent,
            },
          });
          showToast(
            !pf.available ? "Donor availability activated." : "Donor availability paused.",
            "success"
          );
          loadDonorDashboard();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    }

    const donorForm = $("form-donor-section");
    if (donorForm) {
      donorForm.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        try {
          const lastDon = $("ds-last-don").value || null;
          const res = await apiFetch("/api/platform/donor-register", {
            method: "POST",
            body: {
              latitude: Number($("ds-lat").value) || state.coords.latitude,
              longitude: Number($("ds-lon").value) || state.coords.longitude,
              last_donation_date: lastDon,
              available: $("ds-available").checked,
              contact_consent: $("ds-consent").checked,
            },
          });
          showToast(res.message, "success");
          await loadAuthenticatedSession();
          loadDonorDashboard();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    }
  }

  /* ------------------------------------------------------------------------
     13. Notifications, Demo Seeder, Issues, Privacy, Terms & Deep-Links
     ------------------------------------------------------------------------ */
  async function refreshNotificationBadge() {
    const badge = $("notif-count-badge");
    if (!badge || !state.token) return;
    try {
      const data = await apiFetch("/api/platform/notifications");
      const cnt = Number(data.unread_count || 0);
      if (cnt > 0) {
        badge.textContent = cnt > 9 ? "9+" : String(cnt);
        badge.classList.remove("hidden");
      } else {
        badge.classList.add("hidden");
      }
    } catch (_e) {
      badge.classList.add("hidden");
    }
  }

  async function openNotificationsModal() {
    try {
      const data = await apiFetch("/api/platform/notifications");
      const items = data.items || [];
      let html = "";
      if (!items.length) {
        html = '<p class="section-sub">No emergency alerts or notifications yet.</p>';
      } else {
        html =
          '<div style="display:flex;justify-content:flex-end;margin-bottom:0.65rem;">' +
          '  <button id="btn-mark-notifs-read" type="button" class="btn btn-outline btn-sm">Mark All Read</button>' +
          "</div>" +
          items
            .map(function (n) {
              return (
                '<div style="padding:0.8rem;border:1px solid var(--border);border-radius:var(--radius-md);margin-bottom:0.55rem;background:' +
                (n.is_read ? "var(--surface)" : "var(--accent)") +
                ';">' +
                '  <strong style="display:block;font-size:0.88rem;">' +
                escapeHtml(n.title) +
                "</strong>" +
                '  <p style="margin:0.25rem 0;font-size:0.82rem;color:var(--text-muted);">' +
                escapeHtml(n.message) +
                "</p>" +
                '  <span style="font-size:0.72rem;color:var(--text-soft);">' +
                escapeHtml(formatDateTimeShort(n.created_at)) +
                "</span>" +
                "</div>"
              );
            })
            .join("");
      }
      openModal("Emergency Alerts & Notifications", html);
      const readBtn = $("btn-mark-notifs-read");
      if (readBtn) {
        readBtn.addEventListener("click", async function () {
          await apiFetch("/api/platform/notifications/read-all", { method: "POST" });
          refreshNotificationBadge();
          openNotificationsModal();
        });
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function openIssuesModal() {
    closeDrawer();
    let recentHtml = "";
    try {
      const recent = await apiFetch("/api/hub/issues");
      if (recent && recent.length) {
        recentHtml =
          '<div style="margin-top:1rem;padding-top:0.85rem;border-top:1px solid var(--border);">' +
          '<h4 style="font-size:0.85rem;margin-bottom:0.5rem;">Recent Community Reports</h4>' +
          recent
            .slice(0, 4)
            .map(function (it) {
              return (
                '<div style="font-size:0.8rem;padding:0.5rem 0;border-bottom:1px solid var(--border);">' +
                "<strong>" +
                escapeHtml(it.reporter_name) +
                ":</strong> " +
                escapeHtml(it.description) +
                "</div>"
              );
            })
            .join("") +
          "</div>";
      }
    } catch (_e) {
      /* ignore */
    }

    openModal(
      "Report an Issue or Feedback",
      '<form id="form-modal-issue">' +
        '  <div class="form-group">' +
        '    <label for="iss-desc">Describe the Issue *</label>' +
        '    <textarea id="iss-desc" required minlength="5" placeholder="Tell us any difficulty you experienced..."></textarea>' +
        "  </div>" +
        '  <button type="submit" class="btn btn-primary btn-block">Submit Report</button>' +
        "</form>" +
        recentHtml
    );

    const form = $("form-modal-issue");
    if (form) {
      form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        try {
          await apiFetch("/api/hub/issues", {
            method: "POST",
            body: {
              reporter_name: (state.user && state.user.name) || "Vitalink User",
              description: $("iss-desc").value.trim(),
            },
          });
          closeModal();
          showToast("Thank you. Your report has been recorded.", "success");
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    }
  }

  function openPrivacyModal() {
    closeDrawer();
    openModal(
      "Privacy Policy",
      '<div style="font-size:0.88rem;color:var(--text-muted);display:flex;flex-direction:column;gap:0.7rem;">' +
        "<p><strong>1. Local Laptop Storage &amp; 24h+ Cache:</strong> Your account data is persisted in your local SQLite database and cached locally for at least 24 hours after closing—passwords are never cached.</p>" +
        "<p><strong>2. Public Donor Protection:</strong> Vitalink never exposes donors’ exact residential addresses or exact GPS coordinates publicly.</p>" +
        "<p><strong>3. Password &amp; Session Security:</strong> Passwords are hashed server-side using Argon2id. Sessions can be revoked anytime via Log Out.</p>" +
        "</div>"
    );
  }

  function openTermsModal() {
    closeDrawer();
    openModal(
      "Terms and Conditions",
      '<div style="font-size:0.88rem;color:var(--text-muted);display:flex;flex-direction:column;gap:0.7rem;">' +
        "<p><strong>1. Emergency Use Only:</strong> Vitalink is strictly for genuine medical blood emergencies in India (+91). Immediately after blood transfer, the patient must visit a qualified doctor.</p>" +
        "<p><strong>2. Medical Screening Authority:</strong> Blood-group matching on Vitalink is preliminary. Licensed hospital clinicians hold sole authority to crossmatch and clear any donation.</p>" +
        "</div>"
    );
  }

  async function submitDeepLinkDonorDecision(decision, stayOnView) {
    if (!state.respondParams) return;
    try {
      await apiFetch("/api/hub/donor-decision", {
        method: "POST",
        body: {
          request_id: state.respondParams.request_id,
          donor_id: state.respondParams.donor_id,
          decision: decision,
        },
      });
      const statusBanner = $("resp-status-banner");
      if (decision === "accept") {
        localStorage.setItem(ACTIVE_SESSION_REQ_KEY, String(state.respondParams.request_id));
        if (statusBanner) {
          statusBanner.classList.remove("hidden");
          statusBanner.innerHTML =
            "<strong>ACCEPTED:</strong> You accepted this emergency blood need. Live coordination with the requester is now active!";
        }
        showToast("Emergency need ACCEPTED! Requester notified.", "success");
      } else {
        if (statusBanner) {
          statusBanner.classList.remove("hidden");
          statusBanner.innerHTML =
            "<strong>REJECTED:</strong> You declined this emergency request. The requester has been notified.";
        }
        showToast("Emergency need rejected.");
      }
      if (!stayOnView) {
        setTimeout(function () {
          window.history.replaceState({}, "", "/");
          navigateTo(state.token ? "home" : "auth");
        }, 1200);
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function checkDeepLinkResponder() {
    const params = new URLSearchParams(window.location.search);
    const reqId = params.get("respond");
    const donorId = params.get("donor");
    if (!reqId || !donorId) return false;

    state.respondParams = { request_id: Number(reqId), donor_id: Number(donorId) };
    try {
      const sess = await apiFetch("/api/hub/request-session/" + encodeURIComponent(reqId));
      $("resp-blood-badge").textContent = sess.blood_group || "Blood";
      $("resp-message-box").textContent =
        (sess.message_text || "Urgent blood donation requested near your location.") +
        "\n\nPacks Needed: " +
        (sess.units_needed || 1) +
        "\nRequester: " +
        (sess.requester_name || "Emergency Patient");
      showOnlySection("view-donor-respond");
      // Deliberately no automatic decision here. The donor must press Accept or Decline themselves.
      return true;
    } catch (_e) {
      return false;
    }
  }

  function bindDeepLinkButtons() {
    if ($("btn-donor-accept")) {
      $("btn-donor-accept").addEventListener("click", function () {
        submitDeepLinkDonorDecision("accept", false);
      });
    }
    if ($("btn-donor-decline")) {
      $("btn-donor-decline").addEventListener("click", function () {
        submitDeepLinkDonorDecision("decline", false);
      });
    }
  }

  /* ------------------------------------------------------------------------
     14. Global Event Wiring & Instant Cache-First Boot
     ------------------------------------------------------------------------ */
  function bindGlobalShellEvents() {
    if ($("btn-open-drawer")) $("btn-open-drawer").addEventListener("click", openDrawer);
    if ($("btn-close-drawer")) $("btn-close-drawer").addEventListener("click", closeDrawer);
    if ($("drawer-backdrop")) $("drawer-backdrop").addEventListener("click", closeDrawer);

    if ($("btn-close-modal")) $("btn-close-modal").addEventListener("click", closeModal);
    if ($("app-modal")) {
      $("app-modal").addEventListener("click", function (ev) {
        if (ev.target === $("app-modal")) closeModal();
      });
    }

    if ($("nav-logo-home")) {
      $("nav-logo-home").addEventListener("click", function () {
        navigateTo(state.token ? "home" : "auth");
      });
    }

    if ($("nav-auth-btn")) {
      $("nav-auth-btn").addEventListener("click", function () {
        if (state.token && state.user) {
          performLogout();
        } else {
          navigateTo("auth");
        }
      });
    }
    if ($("drawer-logout-btn")) {
      $("drawer-logout-btn").addEventListener("click", performLogout);
    }

    if ($("btn-notifications")) {
      $("btn-notifications").addEventListener("click", openNotificationsModal);
    }

    if ($("btn-home-my-requests")) {
      $("btn-home-my-requests").addEventListener("click", function () {
        navigateTo("request-blood");
      });
    }

    if ($("btn-retry-location")) {
      $("btn-retry-location").addEventListener("click", async function () {
        const res = await requestBrowserGeolocation(false);
        if (res.granted) {
          showToast("Location access granted!", "success");
        }
        navigateTo(state.token ? "home" : "auth");
      });
    }

    if ($("drawer-seed-demo")) {
      $("drawer-seed-demo").addEventListener("click", async function () {
        closeDrawer();
        try {
          const res = await apiFetch("/api/hub/generate-demo", {
            method: "POST",
            body: {
              mode: "add_batch",
              latitude: state.coords.latitude,
              longitude: state.coords.longitude,
              include_nearby_bank: true,
            },
          });
          showToast(
            "Added " + res.donors_added + " demo donors & hospitals near you!",
            "success"
          );
          refreshCurrentViewData();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    }

    if ($("drawer-open-issues")) $("drawer-open-issues").addEventListener("click", openIssuesModal);
    if ($("footer-issues-btn")) $("footer-issues-btn").addEventListener("click", openIssuesModal);
    if ($("drawer-open-privacy")) $("drawer-open-privacy").addEventListener("click", openPrivacyModal);
    if ($("footer-privacy-btn")) $("footer-privacy-btn").addEventListener("click", openPrivacyModal);
    if ($("drawer-open-terms")) $("drawer-open-terms").addEventListener("click", openTermsModal);
    if ($("footer-terms-btn")) $("footer-terms-btn").addEventListener("click", openTermsModal);

    const navTriggers = document.querySelectorAll("[data-nav]");
    for (let i = 0; i < navTriggers.length; i++) {
      navTriggers[i].addEventListener("click", function () {
        const dest = this.getAttribute("data-nav");
        if (dest) navigateTo(dest);
      });
    }
  }

  window.toggleBloodWaveTheme = toggleBloodWaveTheme;
  window.loadDonorDashboard = loadDonorDashboard;

  async function loadDemoStatus() {
    const panel = $("demo-accounts-panel");
    const list = $("demo-accounts-list");
    const drawerItem = $("drawer-seed-demo");
    let status = { enabled: false, accounts: [] };
    try {
      status = await apiFetch("/demo/status");
    } catch (_e) {
      status = { enabled: false, accounts: [] };
    }
    state.demoStatus = status;
    if (drawerItem) {
      drawerItem.style.display = status.enabled && status.quick_generator ? "" : "none";
    }
    if (!panel || !list) return;
    if (!status.enabled || !status.accounts || !status.accounts.length) {
      panel.classList.add("hidden");
      return;
    }
    list.innerHTML = "";
    status.accounts.forEach(function (account) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-outline btn-sm";
      btn.textContent = account.label + " · " + account.email;
      btn.title = account.description || "";
      btn.addEventListener("click", function () {
        $("login-email").value = account.email;
        $("login-password").value = account.password;
        switchAuthMode("login");
        showToast("Demo account filled in. Press Sign In.", "success");
      });
      list.appendChild(btn);
    });
    panel.classList.remove("hidden");
  }

  async function bootVitalinkApp() {
    initThemeEngine();
    initPullToRefresh();
    bindCacheLifecycleHooks();
    bindGlobalShellEvents();
    bindAuthForms();
    bindEmergencyRequestControls();
    bindFindDonorsControls();
    bindDonorSectionControls();
    bindDeepLinkButtons();
    bindDonationChecklist();

    // 1. Hydrate immediately from 24h+ local laptop cache if present
    const cachedReady = await hydrateFromLaptopCache();
    if (cachedReady) {
      syncAuthVisibility();
      showOnlySection("view-home");
      if (state.dashboardSnapshot) renderDashboardPayload(state.dashboardSnapshot);
      const welcomeEl = $("dashboard-welcome-heading");
      if (welcomeEl && state.user) {
        welcomeEl.textContent = "Welcome back, " + state.user.name + "!";
      }
    }

    // 2. Show demo sign-in accounts when the server has demo data enabled
    await loadDemoStatus();

    const handledDeepLink = await checkDeepLinkResponder();
    if (handledDeepLink) return;

    // 3. Verify & sync live SQLite session
    const restored = await loadAuthenticatedSession();
    if (restored) {
      await requestBrowserGeolocation(false);
      navigateTo("home");
    } else {
      showOnlySection("view-auth");
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bootVitalinkApp);
  } else {
    bootVitalinkApp();
  }
})();
