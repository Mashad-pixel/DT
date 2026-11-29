/* ==========================================================================
   Redobin — Emergency Blood Donor Finder & Voluntary Donation Platform
   Modular Vanilla JavaScript Controller (Zero Frameworks, Zero Emojis)
   Features:
   - Interactive Draggable + Shallow-Water Wave-Physics Theme Switch
   - Long-Drag Elastic Pull-to-Refresh
   - Real Argon2id + JWT Session Auth, Forgot/Reset Password & Profile Editor
   - Live SQLite Dashboard Statistics & Active Emergency Feed
   - 10-Field Emergency Blood Request Form, 7km Bank Check & 6-Stage Tracker
   - 5km / 10km / 20km Privacy-Safe Donor Finder, Leaflet Map & WhatsApp Chat
   - Donor Registration, Donor Dashboard, Verified History & Achievement Badges
   ========================================================================== */

(function () {
  "use strict";

  const TOKEN_STORAGE_KEY = "redobin_token";
  const THEME_STORAGE_KEY = "redobin_theme";
  const ACTIVE_SESSION_REQ_KEY = "redobin_active_req_id";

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
    token: localStorage.getItem(TOKEN_STORAGE_KEY) || sessionStorage.getItem(TOKEN_STORAGE_KEY) || null,
    rememberSession: true,
    user: null,
    currentView: "home",
    coords: {
      latitude: 12.9716,
      longitude: 77.5946,
      granted: false,
    },
    hospitalsCache: [],
    selectedRadiusKm: 5,
    activeEmergencyContext: null,
    donorDashboardCache: null,
    leafletMap: null,
    leafletLayerGroup: null,
    rotatingTimer: null,
    rotatingIndex: 0,
    respondParams: null,
  };

  /* ------------------------------------------------------------------------
     1. DOM Helpers & Toast Notifications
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
    }, 4200);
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

  function defaultRequiredAtLocalValue() {
    const future = new Date(Date.now() + 6 * 3600 * 1000);
    const pad = function (n) {
      return String(n).padStart(2, "0");
    };
    return (
      future.getFullYear() +
      "-" +
      pad(future.getMonth() + 1) +
      "-" +
      pad(future.getDate()) +
      "T" +
      pad(future.getHours()) +
      ":" +
      pad(future.getMinutes())
    );
  }

  /* ------------------------------------------------------------------------
     2. Authenticated Fetch Wrapper (Zero Sensitive Data in localStorage)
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
    localStorage.removeItem(TOKEN_STORAGE_KEY);
    sessionStorage.removeItem(TOKEN_STORAGE_KEY);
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
     3. Interactive DRAGGABLE + Wave-Physics Theme Switch
        (Left = Light Healthcare Theme | Right = Dark Blood-Red Theme)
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
    const w = Math.max(Math.round(rect.width), 62);
    const h = Math.max(Math.round(rect.height), 32);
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

    // Interpolate background sky between Light Healthcare Blush and Deep Arterial Crimson
    const bgGrad = ctx.createLinearGradient(0, 0, w, h);
    if (pos < 0.5) {
      bgGrad.addColorStop(0, "#FFF5F5");
      bgGrad.addColorStop(1, "#FCE8E8");
    } else {
      bgGrad.addColorStop(0, "#2A050A");
      bgGrad.addColorStop(1, "#470A14");
    }
    ctx.fillStyle = bgGrad;
    ctx.fillRect(0, 0, w, h);

    // Back translucent blood wave layer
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
    ctx.fillStyle = pos < 0.5 ? "rgba(229, 57, 53, 0.34)" : "rgba(183, 28, 28, 0.52)";
    ctx.fill();

    // Front shallow-water spring wave pool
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
      poolGrad.addColorStop(1, "#B71C1C");
    } else {
      poolGrad.addColorStop(0, "#EF5350");
      poolGrad.addColorStop(1, "#7F0000");
    }
    ctx.fillStyle = poolGrad;
    ctx.fill();

    // Draggable floating blood-drop thumb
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

    // Mini inner blood droplet icon inside draggable thumb
    ctx.save();
    ctx.translate(knobX, knobY);
    const s = knobRadius * 0.48;
    ctx.beginPath();
    ctx.moveTo(0, -s * 1.1);
    ctx.bezierCurveTo(s * 0.95, -s * 0.15, s * 0.95, s * 0.95, 0, s * 1.05);
    ctx.bezierCurveTo(-s * 0.95, s * 0.95, -s * 0.95, -s * 0.15, 0, -s * 1.1);
    ctx.closePath();
    ctx.fillStyle = pos < 0.5 ? "#C62828" : "#8E0000";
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
    const labelEl = $("theme-status-label");
    if (labelEl) {
      labelEl.textContent =
        normalized === "dark" ? "Dark Blood-Red Theme" : "Healthcare Light Theme";
    }

    injectWaveSplash(normalized === "dark" ? 0.82 : 0.18, normalized === "dark" ? 0.16 : -0.16);

    if (animateSweep && prevTheme !== normalized) {
      const sweep = $("blood-wave-sweep");
      if (sweep) {
        sweep.classList.remove("sweep-wave-right", "sweep-wave-left");
        void sweep.offsetWidth;
        sweep.classList.add(normalized === "dark" ? "sweep-wave-right" : "sweep-wave-left");
        setTimeout(function () {
          sweep.classList.remove("sweep-wave-right", "sweep-wave-left");
        }, 900);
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
          /* ignore synthetic pointer events */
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
        const labelEl = $("theme-status-label");
        if (labelEl) {
          labelEl.textContent =
            nextRatio >= 0.5 ? "Release for Dark Blood-Red" : "Release for Healthcare Light";
        }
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
        const chosenTheme = releasedPos >= 0.5 ? "dark" : "light";
        applyThemeState(chosenTheme, true);
      }
    }

    buttonEl.addEventListener("pointerup", finishPointerGesture);
    buttonEl.addEventListener("pointercancel", finishPointerGesture);

    // Keyboard accessibility (Enter / Space)
    buttonEl.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter" || ev.key === " ") {
        ev.preventDefault();
        toggleBloodWaveTheme();
      } else if (ev.key === "ArrowRight") {
        ev.preventDefault();
        toggleBloodWaveTheme("dark");
      } else if (ev.key === "ArrowLeft") {
        ev.preventDefault();
        toggleBloodWaveTheme("light");
      }
    });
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
     4. Custom Long-Drag Elastic Pull-to-Refresh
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
          pill.classList.remove("visible", "armed");
          return;
        }
        pullDist = dy;
        const damped = Math.min(130, Math.pow(dy, 0.82));
        shell.style.transform = "translateY(" + damped.toFixed(1) + "px)";
        if (dy > 28) {
          pill.classList.add("visible");
          if (dy >= REFRESH_THRESHOLD) {
            pill.classList.add("armed");
            pill.textContent = "Release now to refresh data";
          } else {
            pill.classList.remove("armed");
            pill.textContent = "Pull further down to refresh...";
          }
        }
      },
      { passive: true }
    );

    window.addEventListener("touchend", function () {
      if (!pulling) return;
      pulling = false;
      shell.style.transition = "transform 0.28s cubic-bezier(0.2, 0.8, 0.2, 1)";
      shell.style.transform = "";
      const shouldRefresh = pullDist >= REFRESH_THRESHOLD;
      pill.classList.remove("visible", "armed");
      pullDist = 0;
      if (shouldRefresh) {
        refreshCurrentViewData();
        showToast("Live data refreshed.", "success");
      }
    });
  }

  /* ------------------------------------------------------------------------
     5. Geolocation Consent Gate
     ------------------------------------------------------------------------ */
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
          syncCoordinateInputs();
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
        { enableHighAccuracy: true, timeout: 7000, maximumAge: 60000 }
      );
    });
  }

  function syncCoordinateInputs() {
    const erLat = $("er-lat");
    const erLon = $("er-lon");
    const dsLat = $("ds-lat");
    const dsLon = $("ds-lon");
    if (erLat && erLon && ($("er-hospital-select") || {}).value === "MANUAL") {
      erLat.value = state.coords.latitude;
      erLon.value = state.coords.longitude;
    }
    if (dsLat && dsLon) {
      dsLat.value = state.coords.latitude;
      dsLon.value = state.coords.longitude;
    }
  }

  /* ------------------------------------------------------------------------
     6. View Router, Slide Drawer & Modal Dialog
     ------------------------------------------------------------------------ */
  const ALL_VIEW_IDS = [
    "view-location-exit",
    "view-auth",
    "view-home",
    "view-request-blood",
    "view-find-donors",
    "view-donate-blood",
    "view-about",
    "view-profile",
    "view-donor-respond",
  ];

  function showOnlySection(sectionId) {
    for (let i = 0; i < ALL_VIEW_IDS.length; i++) {
      const el = $(ALL_VIEW_IDS[i]);
      if (el) {
        if (ALL_VIEW_IDS[i] === sectionId) {
          el.classList.remove("hidden");
        } else {
          el.classList.add("hidden");
        }
      }
    }
  }

  function closeDrawer() {
    const drawer = $("settings-drawer");
    const backdrop = $("drawer-backdrop");
    if (drawer) drawer.classList.remove("open");
    if (backdrop) backdrop.classList.remove("open");
  }

  function openDrawer() {
    const drawer = $("settings-drawer");
    const backdrop = $("drawer-backdrop");
    if (drawer) drawer.classList.add("open");
    if (backdrop) backdrop.classList.add("open");
  }

  function openModal(title, htmlContent) {
    const overlay = $("app-modal");
    const titleEl = $("modal-title");
    const bodyEl = $("modal-body");
    if (!overlay || !titleEl || !bodyEl) return;
    titleEl.textContent = title;
    bodyEl.innerHTML = htmlContent;
    overlay.classList.remove("hidden");
  }

  function closeModal() {
    const overlay = $("app-modal");
    if (overlay) overlay.classList.add("hidden");
  }

  function syncAuthVisibility() {
    const isLogged = Boolean(state.token && state.user);
    const authEls = document.querySelectorAll(".auth-only");
    for (let i = 0; i < authEls.length; i++) {
      if (isLogged) {
        authEls[i].classList.remove("hidden");
      } else {
        authEls[i].classList.add("hidden");
      }
    }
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

  function navigateTo(viewKey) {
    closeDrawer();

    // Require login for protected actions unless visiting 'about' or 'auth'
    const protectedViews = ["home", "request-blood", "donate-blood", "profile"];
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
  }

  function highlightNav(viewKey) {
    const links = document.querySelectorAll("[data-nav]");
    for (let i = 0; i < links.length; i++) {
      const target = links[i].getAttribute("data-nav");
      if (links[i].classList.contains("nav-link") || links[i].classList.contains("drawer-item")) {
        if (target === viewKey) {
          links[i].classList.add("active");
        } else {
          links[i].classList.remove("active");
        }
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
     7. Authentication, Sign-Up, Forgot/Reset Password & Profile
     ------------------------------------------------------------------------ */
  function switchAuthMode(mode) {
    const btnLogin = $("auth-switch-login");
    const btnSignup = $("auth-switch-signup");
    const btnForgot = $("auth-switch-forgot");
    const fLogin = $("form-login");
    const fSignup = $("form-signup");
    const bForgot = $("box-forgot");

    if (btnLogin) btnLogin.classList.toggle("active", mode === "login");
    if (btnSignup) btnSignup.classList.toggle("active", mode === "signup");
    if (btnForgot) btnForgot.classList.toggle("active", mode === "forgot");

    if (fLogin) fLogin.classList.toggle("hidden", mode !== "login");
    if (fSignup) fSignup.classList.toggle("hidden", mode !== "signup");
    if (bForgot) bForgot.classList.toggle("hidden", mode !== "forgot");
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
      refreshNotificationBadge();
      return true;
    } catch (_err) {
      clearAuthSession();
      return false;
    }
  }

  function bindAuthForms() {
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

    // Login Form
    const loginForm = $("form-login");
    if (loginForm) {
      loginForm.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const btn = $("btn-login-submit");
        const remember = $("login-remember") ? $("login-remember").checked : true;
        try {
          if (btn) btn.disabled = true;
          const locRes = await requestBrowserGeolocation(true);
          if (locRes.deniedHard) return;

          const tokRes = await apiFetch("/auth/login", {
            method: "POST",
            body: {
              email: $("login-email").value.trim(),
              password: $("login-password").value,
            },
          });
          saveAuthToken(tokRes.access_token, remember);
          $("login-password").value = "";
          await loadAuthenticatedSession();
          showToast("Signed in successfully.", "success");
          navigateTo("home");
        } catch (err) {
          showToast(err.message, "error");
        } finally {
          if (btn) btn.disabled = false;
        }
      });
    }

    // Sign-Up Form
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

        try {
          if (btn) btn.disabled = true;
          const locRes = await requestBrowserGeolocation(true);
          if (locRes.deniedHard) return;

          const res = await apiFetch("/api/platform/signup", {
            method: "POST",
            body: {
              name: $("su-name").value.trim(),
              email: $("su-email").value.trim(),
              phone: $("su-phone").value.trim(),
              password: $("su-password").value,
              confirm_password: $("su-confirm").value,
              gender: $("su-gender").value || null,
              blood_group: $("su-blood").value,
              city: $("su-city").value.trim(),
              location_consent: true,
              latitude: state.coords.latitude,
              longitude: state.coords.longitude,
            },
          });
          saveAuthToken(res.access_token, true);
          $("su-password").value = "";
          $("su-confirm").value = "";
          await loadAuthenticatedSession();
          showToast("Account created! Welcome to Redobin.", "success");
          navigateTo("home");
        } catch (err) {
          showToast(err.message, "error");
        } finally {
          if (btn) btn.disabled = false;
        }
      });
    }

    // Forgot Password Step 1
    const forgotReqForm = $("form-forgot-request");
    if (forgotReqForm) {
      forgotReqForm.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        try {
          const res = await apiFetch("/api/platform/forgot-password", {
            method: "POST",
            body: { email: $("fp-email").value.trim() },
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
          showToast("Password reset instructions ready.", "success");
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    }

    // Forgot Password Step 2
    const forgotResetForm = $("form-forgot-reset");
    if (forgotResetForm) {
      forgotResetForm.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        try {
          const res = await apiFetch("/api/platform/reset-password", {
            method: "POST",
            body: {
              token: $("fp-token").value.trim(),
              new_password: $("fp-new-pw").value,
              confirm_password: $("fp-confirm-pw").value,
            },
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
        try {
          const consent = $("pf-loc-consent").checked;
          if (consent) {
            await requestBrowserGeolocation(false);
          }
          const updated = await apiFetch("/api/platform/profile", {
            method: "PUT",
            body: {
              name: $("pf-name").value.trim(),
              phone: $("pf-phone").value.trim(),
              city: $("pf-city").value.trim() || null,
              blood_group: $("pf-blood").value,
              gender: $("pf-gender").value || null,
              location_consent: consent,
              latitude: consent ? state.coords.latitude : null,
              longitude: consent ? state.coords.longitude : null,
            },
          });
          state.user = updated;
          syncAuthVisibility();
          showToast("Profile updated successfully.", "success");
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    }
  }

  async function loadProfileEditor() {
    try {
      const p = await apiFetch("/api/platform/profile");
      state.user = p;
      $("pf-name").value = p.name || "";
      $("pf-email").value = p.email || "";
      $("pf-phone").value = p.phone || "";
      $("pf-city").value = p.city || "";
      if (p.blood_group) $("pf-blood").value = p.blood_group;
      $("pf-gender").value = p.gender || "";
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
      /* session already expired */
    }
    clearAuthSession();
    closeDrawer();
    showToast("You have been logged out.");
    showOnlySection("view-auth");
  }

  /* ------------------------------------------------------------------------
     8. Main Dashboard (Real SQLite Statistics + Active Feed + Live Session)
     ------------------------------------------------------------------------ */
  async function loadHomeDashboard() {
    const welcomeEl = $("dashboard-welcome-heading");
    if (welcomeEl && state.user) {
      welcomeEl.textContent = "Welcome back, " + state.user.name + "!";
    }

    try {
      const q =
        "?latitude=" +
        encodeURIComponent(state.coords.latitude) +
        "&longitude=" +
        encodeURIComponent(state.coords.longitude) +
        "&radius_km=5.0";
      const data = await apiFetch("/api/platform/dashboard" + q);
      const st = data.stats || {};
      $("stat-active-requests").textContent = String(st.active_emergency_requests || 0);
      $("stat-nearby-donors").textContent = String(st.nearby_available_donors || 0);
      $("stat-total-donors").textContent = String(st.total_registered_donors || 0);
      $("stat-fulfilled-requests").textContent = String(st.fulfilled_requests || 0);

      renderDashboardActiveRequests(data.active_requests || []);
      await checkActiveLiveLocationBanner();
    } catch (err) {
      showToast(err.message, "error");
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
          '      <p class="section-sub" style="font-size:0.82rem;">Patient: ' +
          escapeHtml(req.patient_name) +
          " (" +
          escapeHtml(req.units_needed) +
          " unit(s)) · Needed by " +
          escapeHtml(formatDateTimeShort(req.required_at)) +
          "</p>" +
          "    </div>" +
          '    <span class="blood-badge">' +
          escapeHtml(req.blood_group) +
          "</span>" +
          "  </div>" +
          '  <p style="margin:0;font-size:0.85rem;color:var(--text-muted);">' +
          escapeHtml(req.hospital_location) +
          "</p>" +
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
        };
        if ($("fd-blood-group")) {
          $("fd-blood-group").value = state.activeEmergencyContext.blood_group;
        }
        state.coords.latitude = state.activeEmergencyContext.latitude;
        state.coords.longitude = state.activeEmergencyContext.longitude;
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
      banner.classList.remove("hidden");
      banner.innerHTML =
        '<div style="display:flex;align-items:center;justify-content:space-between;gap:0.8rem;flex-wrap:wrap;">' +
        "  <div>" +
        '    <strong style="color:var(--success);display:block;">Live Donor Coordination Active</strong>' +
        '    <span style="font-size:0.85rem;color:var(--text-muted);">Donor ' +
        escapeHtml(dLoc.name) +
        " accepted your request. Approximate live coordinates shared until transfusion handoff completes.</span>" +
        "  </div>" +
        '  <button id="btn-end-live-sharing" type="button" class="btn btn-success btn-sm">Blood Accepted — End Location Sharing</button>' +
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
     9. Emergency Blood Request Form, 7km Bank Check & 6-Stage Tracker
     ------------------------------------------------------------------------ */
  async function prepareEmergencyRequestView() {
    const reqAtInput = $("er-required-at");
    if (reqAtInput && !reqAtInput.value) {
      reqAtInput.value = defaultRequiredAtLocalValue();
    }
    if ($("er-phone") && !$("er-phone").value.trim() && state.user && state.user.phone) {
      $("er-phone").value = state.user.phone;
    }

    try {
      const hospitals = await apiFetch(
        "/api/platform/hospitals?latitude=" +
          encodeURIComponent(state.coords.latitude) +
          "&longitude=" +
          encodeURIComponent(state.coords.longitude)
      );
      state.hospitalsCache = hospitals || [];
      populateHospitalDropdown(state.hospitalsCache);
    } catch (_e) {
      /* fallback to manual entry */
    }

    await loadMyRequestsTracker();
  }

  function populateHospitalDropdown(hospitals) {
    const sel = $("er-hospital-select");
    if (!sel) return;
    const prev = sel.value;
    let html = '<option value="MANUAL">Hospital not listed — Enter manually below</option>';
    for (let i = 0; i < hospitals.length; i++) {
      const h = hospitals[i];
      html +=
        '<option value="' +
        h.id +
        '">' +
        escapeHtml(h.name) +
        " (" +
        h.distance_km +
        " km" +
        (h.verified ? " · Verified" : "") +
        ")</option>";
    }
    sel.innerHTML = html;
    if (prev && prev !== "MANUAL") {
      sel.value = prev;
    } else if (hospitals.length > 0 && !$("er-hospital-manual").value) {
      sel.value = String(hospitals[0].id);
    }
    syncHospitalSelectFields();
  }

  function syncHospitalSelectFields() {
    const sel = $("er-hospital-select");
    const manualWrap = $("er-manual-hosp-wrap");
    if (!sel || !manualWrap) return;

    if (sel.value === "MANUAL") {
      manualWrap.classList.remove("hidden");
      return;
    }
    manualWrap.classList.add("hidden");
    const chosenId = Number(sel.value);
    for (let i = 0; i < state.hospitalsCache.length; i++) {
      const h = state.hospitalsCache[i];
      if (h.id === chosenId) {
        $("er-hospital-location").value = h.address || h.name;
        $("er-lat").value = h.latitude;
        $("er-lon").value = h.longitude;
        break;
      }
    }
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
    const sel = $("er-hospital-select");
    if (sel) {
      sel.addEventListener("change", syncHospitalSelectFields);
    }

    const gpsBtn = $("btn-er-detect-gps");
    if (gpsBtn) {
      gpsBtn.addEventListener("click", async function () {
        const res = await requestBrowserGeolocation(false);
        $("er-lat").value = res.coords.latitude;
        $("er-lon").value = res.coords.longitude;
        if (!$("er-hospital-location").value.trim()) {
          $("er-hospital-location").value =
            "Detected GPS (" + res.coords.latitude + ", " + res.coords.longitude + ")";
        }
        showToast("Coordinates updated.", "success");
      });
    }

    // 7 km Blood Bank First Check + Rotating Escalation Prompt
    const checkBankBtn = $("btn-quick-7km-bank-check");
    if (checkBankBtn) {
      checkBankBtn.addEventListener("click", async function () {
        const lat = Number($("er-lat").value) || state.coords.latitude;
        const lon = Number($("er-lon").value) || state.coords.longitude;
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
              '<p style="margin:0.35rem 0 0;">Use the button below to search compatible individual donors within 5 km.</p>' +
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

    const jump5kmBtn = $("btn-7km-jump-donors");
    if (jump5kmBtn) {
      jump5kmBtn.addEventListener("click", function () {
        const bg = $("er-blood-group").value;
        state.selectedRadiusKm = 5;
        if ($("fd-blood-group")) $("fd-blood-group").value = bg;
        state.coords.latitude = Number($("er-lat").value) || state.coords.latitude;
        state.coords.longitude = Number($("er-lon").value) || state.coords.longitude;
        navigateTo("find-donors");
      });
    }

    // Submit 10-Field Emergency Blood Request Form
    const erForm = $("form-emergency-detailed");
    if (erForm) {
      erForm.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const hospVal = $("er-hospital-select").value;
        const isManual = hospVal === "MANUAL";
        const manualName = $("er-hospital-manual").value.trim();

        if (isManual && manualName.length < 2) {
          showToast("Please enter the hospital name manually.", "error");
          return;
        }

        const reqDateRaw = $("er-required-at").value;
        const reqDateIso = reqDateRaw
          ? new Date(reqDateRaw).toISOString()
          : new Date(Date.now() + 6 * 3600 * 1000).toISOString();

        try {
          const res = await apiFetch("/api/platform/emergency-requests", {
            method: "POST",
            body: {
              patient_name: $("er-patient-name").value.trim(),
              patient_age: Number($("er-patient-age").value),
              patient_gender: $("er-patient-gender").value,
              blood_group: $("er-blood-group").value,
              units_needed: Number($("er-units").value),
              hospital_id: isManual ? null : Number(hospVal),
              manual_hospital_name: isManual ? manualName : null,
              hospital_location: $("er-hospital-location").value.trim(),
              contact_phone: $("er-phone").value.trim(),
              emergency_description: $("er-description").value.trim(),
              required_at: reqDateIso,
              urgency: "critical",
              latitude: Number($("er-lat").value),
              longitude: Number($("er-lon").value),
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
          };

          const confCard = $("er-confirmation-card");
          if (confCard) confCard.classList.remove("hidden");
          $("er-created-code").textContent = created.request_code;
          $("er-confirmation-msg").textContent = res.confirmation_message;
          $("er-summary-preview").textContent = res.summary_text;

          showToast("Emergency request " + created.request_code + " saved!", "success");
          await loadMyRequestsTracker();
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    }

    const searchAfterSubmitBtn = $("btn-after-submit-search-donors");
    if (searchAfterSubmitBtn) {
      searchAfterSubmitBtn.addEventListener("click", function () {
        if (state.activeEmergencyContext) {
          if ($("fd-blood-group")) {
            $("fd-blood-group").value = state.activeEmergencyContext.blood_group;
          }
          state.coords.latitude = state.activeEmergencyContext.latitude;
          state.coords.longitude = state.activeEmergencyContext.longitude;
        }
        state.selectedRadiusKm = 5;
        syncRadiusPillUI();
        navigateTo("find-donors");
      });
    }
  }

  async function loadMyRequestsTracker() {
    const listEl = $("my-requests-tracker-list");
    if (!listEl || !state.token) return;

    try {
      const items = await apiFetch("/api/platform/my-requests");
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
            escapeHtml(req.patient_name) +
            " — " +
            escapeHtml(req.hospital_name) +
            "</h4>" +
            '      <span style="font-size:0.78rem;color:var(--text-soft);">' +
            req.units_needed +
            " unit(s) · Accepted donors: " +
            req.accepted_count +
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
          };
          if ($("fd-blood-group")) {
            $("fd-blood-group").value = state.activeEmergencyContext.blood_group;
          }
          state.coords.latitude = state.activeEmergencyContext.latitude;
          state.coords.longitude = state.activeEmergencyContext.longitude;
          navigateTo("find-donors");
        });
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  /* ------------------------------------------------------------------------
     10. Find Blood Donors Nearby (5/10/20 km), WhatsApp & Leaflet Map
     ------------------------------------------------------------------------ */
  function syncRadiusPillUI() {
    const pills = document.querySelectorAll(".radius-pill");
    for (let i = 0; i < pills.length; i++) {
      const r = Number(pills[i].getAttribute("data-radius"));
      if (r === state.selectedRadiusKm) {
        pills[i].className = "btn btn-primary btn-sm radius-pill";
      } else {
        pills[i].className = "btn btn-outline btn-sm radius-pill";
      }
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
      $("fd-blood-group").addEventListener("change", function () {
        loadFindDonorsAndMap();
      });
    }
    if ($("btn-fd-run")) {
      $("btn-fd-run").addEventListener("click", function () {
        loadFindDonorsAndMap();
      });
    }
    if ($("btn-fd-gps")) {
      $("btn-fd-gps").addEventListener("click", async function () {
        await requestBrowserGeolocation(false);
        showToast("Searching around your browser location.", "success");
        loadFindDonorsAndMap();
        loadHospitalsDirectory();
      });
    }

    if ($("btn-hosp-search")) {
      $("btn-hosp-search").addEventListener("click", function () {
        loadHospitalsDirectory();
      });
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
    const lat = state.coords.latitude;
    const lon = state.coords.longitude;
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

    wrap.innerHTML = donors
      .map(function (d) {
        const availClass = d.available ? "pill-available" : "pill-unavailable";
        const verifiedHtml = d.verified_donor
          ? '<span class="pill pill-verified">Verified Donor (' +
            d.verified_donations_count +
            ")</span>"
          : "";
        const lastDonHtml = d.last_donation_date
          ? "Last donated: " + escapeHtml(formatDateShort(d.last_donation_date))
          : "First-time / No recent donation logged";

        const waButton = d.can_contact_whatsapp
          ? '<button type="button" class="btn btn-whatsapp btn-sm js-contact-wa" data-donor-id="' +
            d.donor_id +
            '" data-bg="' +
            escapeHtml(requestedBloodGroup) +
            '">' +
            '<svg class="svg-icon sm" viewBox="0 0 24 24"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"></path></svg>' +
            "<span>Contact on WhatsApp</span></button>"
          : '<span class="form-hint">Direct contact unavailable while donor is in cooldown/offline</span>';

        return (
          '<article class="donor-card">' +
          '  <div class="donor-card-top">' +
          "    <div>" +
          '      <h4 style="margin:0 0 0.25rem;font-size:1.02rem;">' +
          escapeHtml(d.display_name) +
          "</h4>" +
          '      <div class="donor-meta-list">' +
          '        <span class="pill ' +
          availClass +
          '">' +
          escapeHtml(d.availability_label) +
          "</span>" +
          verifiedHtml +
          "        <span>Approx. " +
          d.approximate_distance_km +
          " km away · " +
          escapeHtml(d.city) +
          "</span>" +
          "      </div>" +
          "    </div>" +
          '    <span class="blood-badge">' +
          escapeHtml(d.blood_group) +
          "</span>" +
          "  </div>" +
          '  <div style="display:flex;align-items:center;justify-content:space-between;gap:0.65rem;flex-wrap:wrap;">' +
          '    <span style="font-size:0.79rem;color:var(--text-soft);">' +
          lastDonHtml +
          "</span>" +
          waButton +
          "  </div>" +
          "</article>"
        );
      })
      .join("");

    const waBtns = wrap.querySelectorAll(".js-contact-wa");
    for (let i = 0; i < waBtns.length; i++) {
      waBtns[i].addEventListener("click", async function () {
        if (!state.token) {
          showToast("Please sign in first to contact consenting donors.", "error");
          navigateTo("auth");
          return;
        }
        const donorId = Number(this.getAttribute("data-donor-id"));
        const bg = this.getAttribute("data-bg") || "O+";
        const ctx = state.activeEmergencyContext || {};
        try {
          const res = await apiFetch("/api/platform/contact-whatsapp", {
            method: "POST",
            body: {
              donor_id: donorId,
              request_id: ctx.request_id || null,
              blood_group: ctx.blood_group || bg,
              units_needed: ctx.units_needed || 1,
              patient_age: ctx.patient_age != null ? ctx.patient_age : null,
              hospital_name: ctx.hospital_name || "Verified Local Hospital",
              hospital_location: ctx.hospital_location || (state.user && state.user.city) || "Emergency Ward",
            },
          });

          const popup = window.open(res.whatsapp_url, "_blank", "noopener,noreferrer");
          if (!popup) {
            openModal(
              "WhatsApp Coordination Ready",
              '<p class="section-sub" style="margin-bottom:0.75rem;">Click below to launch WhatsApp with the pre-filled emergency message for <strong>' +
                escapeHtml(res.donor_display_name) +
                "</strong>:</p>" +
                '<pre class="summary-pre">' +
                escapeHtml(res.prefilled_message) +
                "</pre>" +
                '<a href="' +
                escapeHtml(res.whatsapp_url) +
                '" target="_blank" rel="noopener noreferrer" class="btn btn-whatsapp btn-block">Open WhatsApp Chat</a>'
            );
          } else {
            showToast("Opening WhatsApp coordination chat...", "success");
          }
        } catch (err) {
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

    // Emergency search radius circle
    const circle = L.circle([centerLat, centerLon], {
      radius: radiusKm * 1000,
      color: "#C62828",
      weight: 2,
      fillColor: "#FCE8E8",
      fillOpacity: 0.22,
    }).addTo(state.leafletLayerGroup);

    // Search origin pin
    L.circleMarker([centerLat, centerLon], {
      radius: 8,
      color: "#FFFFFF",
      weight: 2,
      fillColor: "#1E293B",
      fillOpacity: 1,
    })
      .bindPopup("<strong>Emergency Search Center</strong><br/>Radius: " + radiusKm + " km")
      .addTo(state.leafletLayerGroup);

    // Privacy-offset donor markers (approximate neighborhood coordinates only)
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

    // Verified hospital markers (within 25 km)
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
          "<strong>Hospital: " +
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
      const url =
        "/api/platform/hospitals?latitude=" +
        encodeURIComponent(state.coords.latitude) +
        "&longitude=" +
        encodeURIComponent(state.coords.longitude) +
        (qVal ? "&q=" + encodeURIComponent(qVal) : "");
      const hospitals = await apiFetch(url);

      if (!hospitals.length) {
        grid.innerHTML =
          '<div class="empty-box" style="grid-column:1 / -1;"><p style="margin:0;">No matching hospitals or blood banks found.</p></div>';
        return;
      }

      grid.innerHTML = hospitals
        .map(function (h) {
          return (
            '<div class="donor-card">' +
            '  <div style="display:flex;justify-content:space-between;gap:0.5rem;align-items:flex-start;">' +
            '    <h4 style="margin:0;font-size:0.98rem;">' +
            escapeHtml(h.name) +
            "</h4>" +
            '    <span class="pill ' +
            (h.verified ? "pill-available" : "pill-stage") +
            '">' +
            (h.verified ? "Verified" : "Community Listed") +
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
     11. Donate Your Blood & Donor Dashboard (Badges, History, Availability)
     ------------------------------------------------------------------------ */
  function switchDonorTab(subTab) {
    const btnDash = $("tab-donor-dashboard");
    const btnReg = $("tab-donor-register");
    const subDash = $("subview-donor-dashboard");
    const subReg = $("subview-donor-register");

    const isDash = subTab === "dashboard";
    if (btnDash) btnDash.className = isDash ? "btn btn-primary btn-sm" : "btn btn-outline btn-sm";
    if (btnReg) btnReg.className = !isDash ? "btn btn-primary btn-sm" : "btn btn-outline btn-sm";
    if (subDash) subDash.classList.toggle("hidden", !isDash);
    if (subReg) subReg.classList.toggle("hidden", isDash);
  }

  async function loadDonorDashboard() {
    if (!state.token) return;
    switchDonorTab("dashboard");

    // Pre-fill donor registration form from user account defaults
    if (state.user) {
      if ($("ds-name") && !$("ds-name").value) $("ds-name").value = state.user.name || "";
      if ($("ds-phone") && !$("ds-phone").value) $("ds-phone").value = state.user.phone || "";
      if ($("ds-city") && !$("ds-city").value) $("ds-city").value = state.user.city || "";
      if ($("ds-blood") && state.user.blood_group) $("ds-blood").value = state.user.blood_group;
    }

    try {
      const data = await apiFetch("/api/platform/donor-dashboard");
      state.donorDashboardCache = data;

      if (!data.registered) {
        $("donor-dash-unregistered").classList.remove("hidden");
        $("donor-dash-content").classList.add("hidden");
        return;
      }

      $("donor-dash-unregistered").classList.add("hidden");
      $("donor-dash-content").classList.remove("hidden");

      const pf = data.profile;
      // Sync edit form with existing donor profile
      $("ds-name").value = pf.full_name || "";
      $("ds-age").value = pf.age || 25;
      $("ds-blood").value = pf.blood_group || "O+";
      $("ds-gender").value = pf.gender === "female" ? "female" : "male";
      $("ds-last-don").value = pf.last_donation_date || "";
      $("ds-phone").value = pf.phone || "";
      $("ds-city").value = pf.city || "";
      $("ds-lat").value = pf.latitude;
      $("ds-lon").value = pf.longitude;
      $("ds-available").checked = Boolean(pf.available);
      $("ds-consent").checked = Boolean(pf.contact_consent);

      $("dd-blood-group").textContent = pf.blood_group;
      $("dd-name").textContent = pf.full_name;
      $("dd-meta").textContent =
        pf.city +
        " · Age " +
        pf.age +
        (pf.last_donation_date ? " · Last donated " + formatDateShort(pf.last_donation_date) : "");
      $("dd-times-contacted").textContent = String(pf.times_contacted || 0);
      $("dd-verified-count").textContent = String(pf.verified_donations_count || 0);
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

      // Render 4 Achievement Badges (strictly from verified donations)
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

      // Render Nearby Compatible Emergency Requests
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
                r.units_needed +
                " unit(s) for " +
                escapeHtml(r.patient_name) +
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

      // Render Verified Donation History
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
                " unit(s)</span>" +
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
      $("tab-donor-dashboard").addEventListener("click", function () {
        loadDonorDashboard();
      });
    }
    if ($("tab-donor-register")) {
      $("tab-donor-register").addEventListener("click", function () {
        switchDonorTab("register");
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
              full_name: pf.full_name,
              age: pf.age,
              blood_group: pf.blood_group,
              gender: pf.gender === "female" ? "female" : "male",
              phone: pf.phone,
              city: pf.city,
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
              full_name: $("ds-name").value.trim(),
              age: Number($("ds-age").value),
              blood_group: $("ds-blood").value,
              gender: $("ds-gender").value,
              phone: $("ds-phone").value.trim(),
              city: $("ds-city").value.trim(),
              latitude: Number($("ds-lat").value),
              longitude: Number($("ds-lon").value),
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
     12. In-App Notifications, Demo Seeder, Issues, Privacy & Terms Modals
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
        '    <label for="iss-name">Your Name</label>' +
        '    <input id="iss-name" type="text" value="' +
        escapeHtml((state.user && state.user.name) || "") +
        '" placeholder="Optional" />' +
        "  </div>" +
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
              reporter_name: $("iss-name").value.trim() || "Redobin User",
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
        "<p><strong>1. Consent-First Location Privacy:</strong> Browser geolocation is requested only with your explicit consent to calculate approximate 5–20 km Haversine distances.</p>" +
        "<p><strong>2. Public Donor Protection:</strong> Redobin never exposes donors’ exact residential addresses, exact GPS coordinates, or raw phone numbers in public donor listings or map pins.</p>" +
        "<p><strong>3. Password &amp; Session Security:</strong> Passwords are hashed server-side using Argon2id and never stored or echoed in plaintext. Sessions can be revoked anytime via Log Out.</p>" +
        "<p><strong>4. Voluntary Control:</strong> Donors can pause availability or revoke WhatsApp contact consent at any time from their Donor Dashboard.</p>" +
        "</div>"
    );
  }

  function openTermsModal() {
    closeDrawer();
    openModal(
      "Terms and Conditions",
      '<div style="font-size:0.88rem;color:var(--text-muted);display:flex;flex-direction:column;gap:0.7rem;">' +
        "<p><strong>1. Non-Commercial Voluntary Platform:</strong> Redobin connects patients needing blood with unpaid, voluntary donors. Buying or selling blood is strictly prohibited.</p>" +
        "<p><strong>2. Medical Screening Authority:</strong> Blood-group matching on Redobin is preliminary. Licensed hospital clinicians and blood banks hold sole authority to test, crossmatch, and clear any donation.</p>" +
        "<p><strong>3. Respectful Communication:</strong> Users agree to contact donors solely for genuine hospital-verified transfusion needs and never harass or spam volunteers.</p>" +
        "</div>"
    );
  }

  /* ------------------------------------------------------------------------
     13. WhatsApp Deep-Link Responder (/?respond=<req>&donor=<donor>)
     ------------------------------------------------------------------------ */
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
        sess.message_text || "Urgent blood donation requested near your location.";
      showOnlySection("view-donor-respond");
      return true;
    } catch (_e) {
      return false;
    }
  }

  function bindDeepLinkButtons() {
    async function sendDecision(decision) {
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
        if (decision === "accept") {
          localStorage.setItem(ACTIVE_SESSION_REQ_KEY, String(state.respondParams.request_id));
          showToast("Accepted! Approximate location shared with requester.", "success");
        } else {
          showToast("Request declined.");
        }
        window.history.replaceState({}, "", "/");
        navigateTo(state.token ? "home" : "auth");
      } catch (err) {
        showToast(err.message, "error");
      }
    }

    if ($("btn-donor-accept")) {
      $("btn-donor-accept").addEventListener("click", function () {
        sendDecision("accept");
      });
    }
    if ($("btn-donor-decline")) {
      $("btn-donor-decline").addEventListener("click", function () {
        sendDecision("decline");
      });
    }
  }

  /* ------------------------------------------------------------------------
     14. Global Event Wiring & App Initialization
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

    // Seed Demo Donors Near Current Location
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

    // Wire all [data-nav] elements across Navbar, Drawer, Hero Cards, and Footer
    const navTriggers = document.querySelectorAll("[data-nav]");
    for (let i = 0; i < navTriggers.length; i++) {
      navTriggers[i].addEventListener("click", function () {
        const dest = this.getAttribute("data-nav");
        if (dest) navigateTo(dest);
      });
    }
  }

  // Expose key helpers for inspection and test suite compatibility
  window.toggleBloodWaveTheme = toggleBloodWaveTheme;
  window.loadDonorDashboard = loadDonorDashboard;

  async function bootRedobinApp() {
    initThemeEngine();
    initPullToRefresh();
    bindGlobalShellEvents();
    bindAuthForms();
    bindEmergencyRequestControls();
    bindFindDonorsControls();
    bindDonorSectionControls();
    bindDeepLinkButtons();

    // Ensure baseline seeded database exists on fresh instance
    try {
      await apiFetch("/api/hub/generate-demo", { method: "POST", body: { mode: "ensure" } });
    } catch (_e) {
      /* ignore */
    }

    const handledDeepLink = await checkDeepLinkResponder();
    if (handledDeepLink) return;

    const restored = await loadAuthenticatedSession();
    if (restored) {
      await requestBrowserGeolocation(false);
      navigateTo("home");
    } else {
      showOnlySection("view-auth");
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bootRedobinApp);
  } else {
    bootRedobinApp();
  }
})();
