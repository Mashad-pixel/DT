/* Redobin Mobile Web App Controller */
(function () {
  "use strict";

  const STORAGE_TOKEN = "redobin_token";
  const STORAGE_USER = "redobin_user";
  const STORAGE_PHONE = "redobin_phone";
  const STORAGE_THEME = "redobin_theme";
  const STORAGE_LOC = "redobin_coords";
  const STORAGE_ACTIVE_REQ = "redobin_active_req_id";
  const storedPhone = localStorage.getItem(STORAGE_PHONE);
  const initialPhone = storedPhone === "+919876543210" ? "" : (storedPhone || "");

  const ROTATING_BANK_QUESTIONS = [
    "Couldn't find bank nearby ?",
    "No banks near by ?",
    "Blood bank out of required packs ?",
    "Need direct donors within 5 km right now ?",
  ];

  const ALL_SCREENS = [
    "screen-location-exit",
    "screen-auth",
    "screen-home",
    "screen-ask-step1",
    "screen-bank-results",
    "screen-donor-message",
    "screen-live-session",
    "screen-donor-respond",
    "screen-donate",
    "screen-demo-generator",
    "screen-issues",
    "screen-privacy",
    "screen-terms",
  ];

  const state = {
    currentScreen: "screen-auth",
    historyStack: [],
    token: localStorage.getItem(STORAGE_TOKEN) || null,
    user: safeParse(localStorage.getItem(STORAGE_USER)),
    phone: initialPhone,
    coords: safeParse(localStorage.getItem(STORAGE_LOC)) || null,
    activeRequestId: Number(localStorage.getItem(STORAGE_ACTIVE_REQ)) || null,
    emergencyDraft: {
      blood_group: "A+",
      units_needed: 8,
      patient_sex: "male",
      patient_age: 24,
      contact_phone: "",
      generated_message: "",
    },
    respondParams: null,
    questionTimer: null,
    questionIdx: 0,
    livePollTimer: null,
    sharedMap: null,
    sharedLayer: null,
  };

  function safeParse(raw) {
    if (!raw) return null;
    try {
      return JSON.parse(raw);
    } catch (_e) {
      return null;
    }
  }

  function $(id) {
    return document.getElementById(id);
  }

  function isDemoPhone(phone) {
    return String(phone || "").startsWith("+91000");
  }

  function escapeHtml(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function toast(msg, kind = "info") {
    const stack = $("toast-stack");
    if (!stack) return;
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = msg;
    stack.appendChild(el);
    setTimeout(() => el.remove(), 4000);
  }

  function extractError(payload, status) {
    if (!payload) return `Error (HTTP ${status})`;
    if (typeof payload.detail === "string") return payload.detail;
    if (Array.isArray(payload.detail) && payload.detail.length > 0) {
      return payload.detail
        .map((i) => String(i.msg || "Invalid input").replace(/^Value error,\s*/i, ""))
        .join(" | ");
    }
    return `Error (HTTP ${status})`;
  }

  async function api(path, options = {}) {
    const headers = Object.assign({ Accept: "application/json" }, options.headers || {});
    if (options.body) headers["Content-Type"] = "application/json";
    if (state.token && options.auth !== false) {
      headers["Authorization"] = `Bearer ${state.token}`;
    }
    const res = await fetch(path, {
      method: options.method || "GET",
      headers,
      body: options.body ? JSON.stringify(options.body) : undefined,
    });
    let data = null;
    if ((res.headers.get("content-type") || "").includes("application/json")) {
      data = await res.json();
    }
    if (!res.ok) {
      const err = new Error(extractError(data, res.status));
      err.status = res.status;
      throw err;
    }
    return data;
  }

  /* Compatibility helper preserved for test assertions */
  function loadDonorDashboard() {
    return refreshCurrentScreenData();
  }
  window.loadDonorDashboard = loadDonorDashboard;

  /* -------------------- Theme Management -------------------- */
  function applyTheme(theme) {
    const chosen = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", chosen);
    localStorage.setItem(STORAGE_THEME, chosen);
    const lbl = $("theme-status-label");
    if (lbl) lbl.textContent = chosen === "dark" ? "Dark" : "Light";
  }

  /* -------------------- Left Slide-Out Settings Drawer -------------------- */
  function openDrawer() {
    $("settings-drawer").classList.add("open");
    $("drawer-backdrop").classList.add("open");
  }

  function closeDrawer() {
    $("settings-drawer").classList.remove("open");
    $("drawer-backdrop").classList.remove("open");
  }

  /* -------------------- Custom Long-Drag Pull-to-Refresh -------------------- */
  function setupLongDragPullToRefresh() {
    const shell = $("pull-shell");
    const pill = $("ptr-indicator");
    // Require a long deliberate 175px downward drag at scrollY === 0 before refreshing
    const REQUIRED_RAW_DRAG_PX = 175;
    let startY = null;
    let rawDelta = 0;
    let pulling = false;

    window.addEventListener(
      "touchstart",
      (e) => {
        if (window.scrollY <= 0 && e.touches.length === 1 && !$("settings-drawer").classList.contains("open")) {
          startY = e.touches[0].clientY;
          rawDelta = 0;
          pulling = false;
        } else {
          startY = null;
        }
      },
      { passive: true }
    );

    window.addEventListener(
      "touchmove",
      (e) => {
        if (startY === null) return;
        const dy = e.touches[0].clientY - startY;
        if (dy <= 8 || window.scrollY > 0) {
          if (pulling) resetPull();
          return;
        }

        pulling = true;
        rawDelta = dy;
        if (e.cancelable) e.preventDefault();

        // Elastic downward page translation first so the page visibly moves down before refreshing
        const dampedY = Math.min(115, Math.pow(dy, 0.82) * 1.45);
        shell.classList.add("dragging");
        shell.style.transform = `translateY(${dampedY}px)`;

        pill.style.opacity = Math.min(1, dy / 70).toFixed(2);
        pill.style.transform = `translate(-50%, ${Math.min(14, dampedY - 40)}px)`;

        if (dy >= REQUIRED_RAW_DRAG_PX) {
          pill.classList.add("ready");
          pill.textContent = "Release to refresh Redobin";
        } else {
          pill.classList.remove("ready");
          pill.textContent = "Drag further down to refresh...";
        }
      },
      { passive: false }
    );

    function resetPull() {
      shell.classList.remove("dragging");
      shell.style.transform = "translateY(0px)";
      pill.style.opacity = "0";
      pill.style.transform = "translate(-50%, -80px)";
      pill.classList.remove("ready");
      startY = null;
      pulling = false;
    }

    window.addEventListener("touchend", async () => {
      if (!pulling) {
        startY = null;
        return;
      }
      const triggered = rawDelta >= REQUIRED_RAW_DRAG_PX;
      resetPull();
      if (triggered) {
        toast("Refreshing Redobin...", "info");
        await refreshCurrentScreenData();
      }
    });
  }

  /* -------------------- Mandatory Location Permission Gate -------------------- */
  function requestMandatoryLocation() {
    return new Promise((resolve, reject) => {
      if (!navigator.geolocation) {
        // Fallback only for headless desktop environments lacking geolocation API
        const fallback = state.coords || { latitude: 12.9716, longitude: 77.5946 };
        state.coords = fallback;
        localStorage.setItem(STORAGE_LOC, JSON.stringify(fallback));
        resolve(fallback);
        return;
      }

      navigator.geolocation.getCurrentPosition(
        (pos) => {
          const coords = {
            latitude: Number(pos.coords.latitude.toFixed(6)),
            longitude: Number(pos.coords.longitude.toFixed(6)),
          };
          state.coords = coords;
          localStorage.setItem(STORAGE_LOC, JSON.stringify(coords));
          resolve(coords);
        },
        (err) => {
          if (err && err.code === 1) {
            // PERMISSION_DENIED === 1 -> Strictly exit the user from the page!
            reject(new Error("LOCATION_REFUSED"));
          } else {
            // Indoor GPS timeout (permission was granted, weak satellite lock)
            const fallback = state.coords || { latitude: 12.9716, longitude: 77.5946 };
            state.coords = fallback;
            localStorage.setItem(STORAGE_LOC, JSON.stringify(fallback));
            resolve(fallback);
          }
        },
        { enableHighAccuracy: true, timeout: 8000, maximumAge: 60000 }
      );
    });
  }

  function exitForLocationRefusal() {
    clearAuthSession(false);
    navigateTo("screen-location-exit", { resetHistory: true });
  }

  /* -------------------- Screen Router -------------------- */
  function navigateTo(screenId, opts = {}) {
    if (!opts.fromBack && !opts.resetHistory && state.currentScreen && state.currentScreen !== screenId) {
      state.historyStack.push(state.currentScreen);
    }
    if (opts.resetHistory) {
      state.historyStack = [];
    }

    state.currentScreen = screenId;
    ALL_SCREENS.forEach((id) => {
      const el = $(id);
      if (el) el.classList.toggle("hidden", id !== screenId);
    });

    stopRotatingQuestions();
    if (screenId !== "screen-live-session") {
      stopLiveSessionPolling();
    }

    // Header chrome updates
    const showBack =
      state.historyStack.length > 0 &&
      screenId !== "screen-home" &&
      screenId !== "screen-auth" &&
      screenId !== "screen-location-exit";
    $("btn-nav-back").classList.toggle("hidden", !showBack);

    const loggedIn = Boolean(state.user && state.token);
    $("user-badge").classList.toggle("hidden", !loggedIn);
    $("drawer-logout").classList.toggle("hidden", !loggedIn);
    if (loggedIn) {
      $("user-badge").textContent = state.user.name.split(" ")[0];
    }

    window.scrollTo({ top: 0, behavior: "instant" });

    if (screenId === "screen-home") renderHomeScreen();
    if (screenId === "screen-bank-results") startRotatingQuestions();
    if (screenId === "screen-donate") loadDonateScreen();
    if (screenId === "screen-issues") loadIssuesHistory();
  }

  function goBack() {
    if (state.historyStack.length > 0) {
      const prev = state.historyStack.pop();
      navigateTo(prev, { fromBack: true });
    } else if (state.user) {
      navigateTo("screen-home", { resetHistory: true });
    }
  }

  async function refreshCurrentScreenData() {
    if (state.currentScreen === "screen-home") await renderHomeScreen();
    if (state.currentScreen === "screen-live-session" && state.activeRequestId) {
      await refreshLiveSessionView(state.activeRequestId);
    }
    if (state.currentScreen === "screen-donate") await loadDonateScreen();
    if (state.currentScreen === "screen-issues") await loadIssuesHistory();
  }

  /* -------------------- Auth & Remember User -------------------- */
  function persistAuthSession(token, user, remember) {
    state.token = token;
    state.user = user;
    if (user.phone) {
      state.phone = user.phone;
      localStorage.setItem(STORAGE_PHONE, user.phone);
    }
    if (remember) {
      localStorage.setItem(STORAGE_TOKEN, token);
      localStorage.setItem(STORAGE_USER, JSON.stringify(user));
    }
  }

  function clearAuthSession(clearCoords = false) {
    state.token = null;
    state.user = null;
    localStorage.removeItem(STORAGE_TOKEN);
    localStorage.removeItem(STORAGE_USER);
    if (clearCoords) {
      state.coords = null;
      localStorage.removeItem(STORAGE_LOC);
    }
  }

  /* -------------------- Home Screen -------------------- */
  async function renderHomeScreen() {
    if (!state.user) return;
    $("home-greeting").textContent = `Hi, ${state.user.name}`;
    if (state.coords) {
      $("home-coords-caption").textContent = `📍 Location ready (${state.coords.latitude.toFixed(
        4
      )}, ${state.coords.longitude.toFixed(4)})`;
    }
    $("em-phone").value = state.user.phone || state.phone || "";
    $("dn-name").value = state.user.name || "";
    $("dn-phone").value = state.user.phone || state.phone || "";

    const banner = $("home-active-session");
    if (!state.activeRequestId) {
      banner.classList.add("hidden");
      return;
    }

    try {
      const sess = await api(`/api/hub/request-session/${state.activeRequestId}`, {
        auth: false,
      });
      if (sess.request_status !== "open") {
        localStorage.removeItem(STORAGE_ACTIVE_REQ);
        state.activeRequestId = null;
        banner.classList.add("hidden");
        return;
      }

      banner.classList.remove("hidden");
      if (sess.location_sharing_active) {
        banner.className = "live-banner";
        banner.innerHTML = `
          <div style="font-weight:800;color:var(--green);margin-bottom:0.25rem;">
            🟢 Donor Accepted! Live Location Shared
          </div>
          <div style="font-size:0.83rem;margin-bottom:0.65rem;">
            ${escapeHtml(sess.donor_name)} (${escapeHtml(sess.donor_blood_group)}) accepted your ${escapeHtml(sess.blood_group)} request.
          </div>
          <button type="button" id="btn-resume-live-map" class="btn btn-red btn-sm btn-block">
            Open Live Location &amp; Mark Blood Accepted
          </button>
        `;
      } else {
        banner.className = "live-banner pending";
        banner.innerHTML = `
          <div style="font-weight:800;color:var(--red);margin-bottom:0.25rem;">
            ⏳ Waiting for ${escapeHtml(sess.donor_name || "Donor")} (${escapeHtml(sess.blood_group)})
          </div>
          <div style="font-size:0.82rem;margin-bottom:0.65rem;">
            WhatsApp request sent. Status: <strong>${escapeHtml(sess.donor_response_status)}</strong>
          </div>
          <button type="button" id="btn-resume-live-map" class="btn btn-outline btn-sm btn-block">
            View Request Status
          </button>
        `;
      }

      $("btn-resume-live-map").onclick = () => {
        navigateTo("screen-live-session");
        refreshLiveSessionView(state.activeRequestId);
      };
    } catch (_err) {
      banner.classList.add("hidden");
    }
  }

  /* -------------------- Rotating Questions on 7km Bank Results -------------------- */
  function startRotatingQuestions() {
    stopRotatingQuestions();
    const el = $("rotating-question-text");
    if (!el) return;
    state.questionIdx = 0;
    el.textContent = ROTATING_BANK_QUESTIONS[0];

    state.questionTimer = setInterval(() => {
      el.style.opacity = "0.2";
      setTimeout(() => {
        state.questionIdx = (state.questionIdx + 1) % ROTATING_BANK_QUESTIONS.length;
        el.textContent = ROTATING_BANK_QUESTIONS[state.questionIdx];
        el.style.opacity = "1";
      }, 240);
    }, 2600);
  }

  function stopRotatingQuestions() {
    if (state.questionTimer) {
      clearInterval(state.questionTimer);
      state.questionTimer = null;
    }
  }

  /* -------------------- Emergency Flow: Step 1 (7km Banks) -> Step 2 (Message + 5km Donors) -------------------- */
  async function run7kmBloodBankSearch() {
    const coords = state.coords || { latitude: 12.9716, longitude: 77.5946 };
    const box = $("bank-results-container");
    const sub = $("bank-search-subtitle");
    box.innerHTML = "";

    const res = await api(
      `/api/hub/search-banks?latitude=${coords.latitude}&longitude=${coords.longitude}&radius_km=7.0`,
      { auth: false }
    );

    if (!res.banks_found) {
      sub.textContent = `Checked within 7 km of your location for ${state.emergencyDraft.blood_group} blood.`;
      box.innerHTML = `
        <div class="no-bank-box">
          <div style="font-size:2rem;margin-bottom:0.35rem;">🏥</div>
          <h3>No Blood Bank Nearby</h3>
          <p style="margin:0;font-size:0.86rem;color:var(--text-muted);">
            No registered blood bank was found within a <strong>7 km</strong> radius of your current location.
          </p>
        </div>
      `;
      return;
    }

    sub.textContent = `Found ${res.count} blood bank(s) within 7 km:`;
    box.innerHTML = res.banks
      .map(
        (b) => `
        <div class="result-item">
          <div class="result-top">
            <strong>${escapeHtml(b.name)}</strong>
            <span class="dist-pill">${b.distance_km} km</span>
          </div>
          <div style="font-size:0.83rem;color:var(--text-muted);margin-bottom:0.55rem;">
            ${isDemoPhone(b.phone) ? "Demo contact (not callable)" : `📞 ${escapeHtml(b.phone)}`}
          </div>
          ${isDemoPhone(b.phone) ? "" : `<a href="tel:${escapeHtml(b.phone)}" class="btn btn-outline btn-sm btn-block">Call Blood Bank</a>`}
        </div>
      `
      )
      .join("");
  }

  function prepareGeneratedEmergencyMessage() {
    const d = state.emergencyDraft;
    const packWord = d.units_needed === 1 ? "pack" : "packs";
    const msg = `URGENT BLOOD NEED (Redobin): Requiring ${d.blood_group} blood, ${d.units_needed} ${packWord}, patient is ${d.patient_sex} and ${d.patient_age}yrs old near your location. Please respond if you can help donate!`;
    d.generated_message = msg;
    $("generated-need-message").value = msg;
    $("donors-5km-card").classList.add("hidden");
  }

  async function search5kmCompatibleDonors() {
    const coords = state.coords || { latitude: 12.9716, longitude: 77.5946 };
    const group = state.emergencyDraft.blood_group;

    const res = await api(
      `/api/hub/donors-within-5km?blood_group=${encodeURIComponent(
        group
      )}&latitude=${coords.latitude}&longitude=${coords.longitude}&radius_km=5.0`,
      { auth: false }
    );

    const card = $("donors-5km-card");
    const list = $("donors-5km-list");
    card.classList.remove("hidden");
    $("donors-5km-heading").textContent = `${res.count} Compatible Donor(s) Within 5 km`;

    if (!res.donors.length) {
      list.innerHTML = `
        <div class="no-bank-box" style="margin-bottom:0;">
          <h3>No Compatible Donors in 5 km Yet</h3>
          <p style="font-size:0.84rem;color:var(--text-muted);margin-bottom:0.75rem;">
            Tip: Open <strong>⚙ Settings → Generate Fake Demo Data</strong> on the top-left to add demo donors around your exact GPS location!
          </p>
        </div>
      `;
      return;
    }

    list.innerHTML = res.donors
      .map(
        (donor) => `
        <div class="result-item">
          <div class="result-top">
            <div>
              <span class="blood-pill">${escapeHtml(donor.blood_group)}</span>
              <strong style="margin-left:0.45rem;">${escapeHtml(donor.name)}</strong>
            </div>
            <span class="dist-pill">${donor.distance_km} km</span>
          </div>
          <div style="font-size:0.82rem;color:var(--text-muted);margin-bottom:0.65rem;">
            ${escapeHtml(donor.sex)}, ${donor.age} yrs · ${isDemoPhone(donor.phone) ? "Demo contact (not callable)" : `WhatsApp: ${escapeHtml(donor.phone)}`}
          </div>
          ${isDemoPhone(donor.phone) ? `<button type="button" class="btn btn-outline btn-sm btn-block" disabled>Demo donor — contact disabled</button>` : `<button type="button" class="btn btn-whatsapp btn-sm btn-block" data-choose-donor="${donor.donor_id}">💬 Choose Donor &amp; Send on WhatsApp</button>`}
        </div>
      `
      )
      .join("");
  }

  async function chooseDonorAndOpenWhatsApp(donorId) {
    const coords = state.coords;
    if (!coords) throw new Error("Your location is unavailable. Enable location and try again.");
    // Open synchronously during the click event so popup blockers do not block WhatsApp.
    const whatsappWindow = window.open("about:blank", "_blank");
    if (!whatsappWindow) throw new Error("Allow pop-ups for this site to open WhatsApp.");
    whatsappWindow.opener = null;
    const customMsg = $("generated-need-message").value.trim();

    let created;
    try {
      created = await api("/api/hub/emergency-contact-donor", {
        method: "POST",
        auth: false,
        body: {
          requester_name: state.user ? state.user.name : "Redobin User",
          contact_phone: state.emergencyDraft.contact_phone || state.phone,
          blood_group: state.emergencyDraft.blood_group,
          units_needed: state.emergencyDraft.units_needed,
          patient_sex: state.emergencyDraft.patient_sex,
          patient_age: state.emergencyDraft.patient_age,
          latitude: coords.latitude,
          longitude: coords.longitude,
          donor_id: donorId,
          custom_message: customMsg,
        },
      });
    } catch (err) {
      whatsappWindow.close();
      throw err;
    }

    state.activeRequestId = created.request_id;
    localStorage.setItem(STORAGE_ACTIVE_REQ, String(created.request_id));

    const respondUrl = `${window.location.origin}/${created.respond_query}`;
    const fullWhatsAppText = `${created.message_text}\n\nAccept or Decline on Redobin:\n${respondUrl}`;
    const waLink = `https://wa.me/${created.whatsapp_digits}?text=${encodeURIComponent(
      fullWhatsAppText
    )}`;

    // Navigate the pre-opened tab; the user still confirms sending in WhatsApp.
    whatsappWindow.location.href = waLink;

    navigateTo("screen-live-session");
    await refreshLiveSessionView(created.request_id);
  }

  /* -------------------- Live Session & Mutual Location Sharing -------------------- */
  function stopLiveSessionPolling() {
    if (state.livePollTimer) {
      clearInterval(state.livePollTimer);
      state.livePollTimer = null;
    }
  }

  async function refreshLiveSessionView(requestId) {
    const sess = await api(`/api/hub/request-session/${requestId}`, { auth: false });
    const box = $("live-session-content");
    const mapWrap = $("live-session-map-wrap");

    if (sess.request_status === "fulfilled" || (!sess.location_sharing_active && sess.donor_response_status === "accepted")) {
      stopLiveSessionPolling();
      mapWrap.classList.add("hidden");
      localStorage.removeItem(STORAGE_ACTIVE_REQ);
      state.activeRequestId = null;
      box.innerHTML = `
        <div style="text-align:center;padding:1rem 0;">
          <div style="font-size:2.3rem;margin-bottom:0.4rem;">✅</div>
          <h2 style="color:var(--green);">Blood Accepted — Location Sharing Ended</h2>
          <p class="subtext">
            Live location sharing between donor and requester has been safely terminated.
          </p>
          <button type="button" class="btn btn-outline btn-block" id="btn-back-home-done">
            Back to Home
          </button>
        </div>
      `;
      $("btn-back-home-done").onclick = () => navigateTo("screen-home", { resetHistory: true });
      return;
    }

    if (sess.donor_response_status === "declined") {
      stopLiveSessionPolling();
      mapWrap.classList.add("hidden");
      box.innerHTML = `
        <h2 style="color:var(--red);">Donor Declined Request</h2>
        <p class="subtext">${escapeHtml(sess.donor_name)} is unable to donate right now. Please select another nearby donor within 5 km.</p>
        <button type="button" class="btn btn-red btn-block" id="btn-pick-another-donor">
          Choose Another 5 km Donor
        </button>
      `;
      $("btn-pick-another-donor").onclick = () => navigateTo("screen-donor-message");
      return;
    }

    if (sess.location_sharing_active && sess.shared_locations) {
      const loc = sess.shared_locations;
      box.innerHTML = `
        <span class="dist-pill" style="margin-bottom:0.5rem;display:inline-block;">
          🟢 Mutual Location Sharing Active · ${loc.distance_km} km apart
        </span>
        <h2>${escapeHtml(loc.donor.name)} Accepted!</h2>
        <p class="subtext" style="margin-bottom:0.5rem;">
          Donor (${escapeHtml(loc.donor.blood_group)}) · ${isDemoPhone(loc.donor.phone) ? "Demo contact (not callable)" : `📞 <a href="tel:${escapeHtml(loc.donor.phone)}" style="color:var(--red);font-weight:700;">${escapeHtml(loc.donor.phone)}</a>`}<br/>
          Tap <strong>Blood Accepted</strong> below once blood is received to end live location sharing.
        </p>
      `;
      mapWrap.classList.remove("hidden");
      setTimeout(() => renderSharedMap(loc), 60);
    } else {
      mapWrap.classList.add("hidden");
      const donorPromptHref = `/?respond=${sess.request_id}&donor=${sess.donor_id}`;
      box.innerHTML = `
        <h2>WhatsApp Message Prepared</h2>
        <p class="subtext">
          Waiting for <strong>${escapeHtml(sess.donor_name)}</strong> (${escapeHtml(sess.donor_blood_group)}) to accept or decline the request.
        </p>
        <div class="msg-preview-box">
          <div class="msg-preview-label">Sent Need Summary</div>
          <div style="font-size:0.88rem;">${escapeHtml(sess.message_text || "")}</div>
        </div>
        <a href="${donorPromptHref}" class="btn btn-outline btn-sm btn-block">
          Open Donor's Accept / Decline View (Demo Preview)
        </a>
      `;
    }

    if (!state.livePollTimer) {
      state.livePollTimer = setInterval(() => {
        if (state.currentScreen === "screen-live-session" && state.activeRequestId) {
          refreshLiveSessionView(state.activeRequestId).catch(() => {});
        }
      }, 4000);
    }
  }

  function renderSharedMap(loc) {
    if (typeof window.L === "undefined") return;
    const reqPt = [loc.requester.latitude, loc.requester.longitude];
    const donPt = [loc.donor.latitude, loc.donor.longitude];

    if (!state.sharedMap) {
      state.sharedMap = window.L.map("live-shared-map").setView(reqPt, 13);
      window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: "&copy; OpenStreetMap",
      }).addTo(state.sharedMap);
      state.sharedLayer = window.L.layerGroup().addTo(state.sharedMap);
    } else {
      state.sharedMap.invalidateSize();
      state.sharedLayer.clearLayers();
    }

    window.L.circleMarker(reqPt, {
      radius: 9,
      color: "#991b1b",
      fillColor: "#dc2626",
      fillOpacity: 1,
      weight: 3,
    })
      .bindPopup(`<strong>Requester: ${escapeHtml(loc.requester.name)}</strong>`)
      .addTo(state.sharedLayer);

    window.L.circleMarker(donPt, {
      radius: 9,
      color: "#065f46",
      fillColor: "#10b981",
      fillOpacity: 1,
      weight: 3,
    })
      .bindPopup(`<strong>Donor: ${escapeHtml(loc.donor.name)} (${escapeHtml(loc.donor.blood_group)})</strong>`)
      .addTo(state.sharedLayer);

    const line = window.L.polyline([reqPt, donPt], {
      color: "#dc2626",
      weight: 3,
      dashArray: "6 6",
    }).addTo(state.sharedLayer);

    state.sharedMap.fitBounds(line.getBounds().pad(0.35));
  }

  /* -------------------- Donor Accept / Decline Deep-Link View -------------------- */
  async function openDonorRespondDeepLink(requestId, donorId) {
    try {
      await requestMandatoryLocation();
    } catch (_err) {
      exitForLocationRefusal();
      return;
    }

    const sess = await api(
      `/api/hub/request-session/${requestId}?donor_id=${donorId}`,
      { auth: false }
    );
    state.respondParams = { requestId, donorId };
    $("resp-blood-badge").textContent = `${sess.blood_group} Needed`;
    $("resp-message-box").textContent =
      sess.message_text ||
      `Urgent need: ${sess.blood_group} blood (${sess.units_needed} packs) requested by ${sess.requester_name}.`;

    navigateTo("screen-donor-respond", { resetHistory: true });
  }

  /* -------------------- Donate Blood Screen -------------------- */
  async function loadDonateScreen() {
    const list = $("donate-incoming-list");
    try {
      const ov = await api("/api/hub/overview", { auth: false });
      const openReqs = ov.requests.filter((r) => r.status === "open");
      const firstDonor = ov.donors.find((d) => d.eligible_today);

      if (!openReqs.length) {
        list.innerHTML = `<div class="subtext">No open urgent blood requests right now.</div>`;
        return;
      }

      list.innerHTML = openReqs
        .map((r) => {
          const compatDonor =
            ov.donors.find(
              (d) => d.eligible_today && r.compatible_groups.includes(d.blood_group)
            ) || firstDonor;

          return `
            <div class="result-item">
              <div class="result-top">
                <div>
                  <span class="blood-pill">${escapeHtml(r.blood_group)}</span>
                  <strong style="margin-left:0.4rem;">${escapeHtml(r.hospital_name)}</strong>
                </div>
                <span class="dist-pill">${r.units_fulfilled}/${r.units_needed} packs</span>
              </div>
              <div style="font-size:0.81rem;color:var(--text-muted);margin-bottom:0.6rem;">
                Compatible groups: ${escapeHtml(r.compatible_groups.join(", "))}
              </div>
              ${
                compatDonor
                  ? `<div class="form-row-2">
                       <button type="button" class="btn btn-green btn-sm" data-quick-decision="accept" data-req="${r.id}" data-donor="${compatDonor.id}">✓ Accept</button>
                       <button type="button" class="btn btn-outline btn-sm" data-quick-decision="decline" data-req="${r.id}" data-donor="${compatDonor.id}">✕ Decline</button>
                     </div>`
                  : `<div style="font-size:0.78rem;color:var(--red);">Register above as a compatible donor to accept.</div>`
              }
            </div>
          `;
        })
        .join("");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  /* -------------------- Issues Reporting -------------------- */
  async function loadIssuesHistory() {
    const box = $("issues-history");
    try {
      const items = await api("/api/hub/issues", { auth: false });
      if (!items.length) {
        box.innerHTML = `<div class="subtext">No issues reported yet.</div>`;
        return;
      }
      box.innerHTML =
        `<h3 style="font-size:0.92rem;margin-bottom:0.5rem;">Recent Submitted Issues</h3>` +
        items
          .map(
            (i) => `
          <div class="result-item" style="padding:0.75rem 0.9rem;">
            <div style="font-size:0.76rem;color:var(--text-soft);margin-bottom:0.2rem;">
              #${i.id} · ${escapeHtml(i.reporter_name)}
            </div>
            <div style="font-size:0.86rem;">${escapeHtml(i.description)}</div>
          </div>
        `
          )
          .join("");
    } catch (_err) {
      box.innerHTML = "";
    }
  }

  /* -------------------- Bind All UI Events -------------------- */
  function bindEvents() {
    // Drawer controls
    $("btn-open-drawer").addEventListener("click", openDrawer);
    $("btn-close-drawer").addEventListener("click", closeDrawer);
    $("drawer-backdrop").addEventListener("click", closeDrawer);
    $("btn-nav-back").addEventListener("click", goBack);

    $("brand-home-trigger").addEventListener("click", () => {
      if (state.user && state.token) {
        navigateTo("screen-home", { resetHistory: true });
      }
    });

    // Drawer items
    $("drawer-theme-toggle").addEventListener("click", () => {
      const current = document.documentElement.getAttribute("data-theme") || "light";
      applyTheme(current === "dark" ? "light" : "dark");
    });

    $("drawer-open-demo").addEventListener("click", () => {
      closeDrawer();
      navigateTo("screen-demo-generator");
    });

    $("drawer-open-issues").addEventListener("click", () => {
      closeDrawer();
      navigateTo("screen-issues");
    });

    $("drawer-open-privacy").addEventListener("click", () => {
      closeDrawer();
      navigateTo("screen-privacy");
    });

    $("drawer-open-terms").addEventListener("click", () => {
      closeDrawer();
      navigateTo("screen-terms");
    });

    $("drawer-logout").addEventListener("click", async () => {
      closeDrawer();
      try {
        if (state.token) await api("/auth/logout", { method: "POST" });
      } catch (_e) {
        // Ignore
      }
      clearAuthSession(false);
      toast("Logged out of Redobin.", "info");
      navigateTo("screen-auth", { resetHistory: true });
    });

    // Retry Location after refusal
    $("btn-retry-location").addEventListener("click", async () => {
      try {
        await requestMandatoryLocation();
        toast("Location enabled!", "success");
        navigateTo("screen-auth", { resetHistory: true });
      } catch (_err) {
        toast("Location is still blocked in your browser site settings.", "error");
      }
    });

    // Sign In / Sign Up Toggle
    $("auth-tab-signin").addEventListener("click", () => {
      $("auth-tab-signin").classList.add("active");
      $("auth-tab-signup").classList.remove("active");
      $("form-signin").classList.remove("hidden");
      $("form-signup").classList.add("hidden");
    });

    $("auth-tab-signup").addEventListener("click", () => {
      $("auth-tab-signup").classList.add("active");
      $("auth-tab-signin").classList.remove("active");
      $("form-signup").classList.remove("hidden");
      $("form-signin").classList.add("hidden");
    });

    // Sign In Submit (Checks Mandatory Location First!)
    $("form-signin").addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = $("btn-signin-submit");
      btn.disabled = true;
      try {
        await requestMandatoryLocation();
      } catch (_locErr) {
        btn.disabled = false;
        exitForLocationRefusal();
        return;
      }

      try {
        const loginRes = await api("/auth/login", {
          method: "POST",
          auth: false,
          body: {
            email: $("signin-email").value.trim(),
            password: $("signin-password").value,
          },
        });
        state.token = loginRes.access_token;
        const me = await api("/auth/me");
        persistAuthSession(loginRes.access_token, me, $("signin-remember").checked);
        $("signin-password").value = "";
        toast(`Welcome back, ${me.name}!`, "success");
        navigateTo("screen-home", { resetHistory: true });
      } catch (err) {
        toast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });

    // Sign Up Submit (Checks Mandatory Location First!)
    $("form-signup").addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = $("btn-signup-submit");
      btn.disabled = true;
      try {
        await requestMandatoryLocation();
      } catch (_locErr) {
        btn.disabled = false;
        exitForLocationRefusal();
        return;
      }

      const email = $("signup-email").value.trim();
      const password = $("signup-password").value;
      try {
        await api("/auth/register", {
          method: "POST",
          auth: false,
          body: {
            name: $("signup-name").value.trim(),
            email,
            phone: $("signup-phone").value.trim(),
            password,
            confirm_password: $("signup-confirm").value,
            role: "donor",
          },
        });
        const loginRes = await api("/auth/login", {
          method: "POST",
          auth: false,
          body: { email, password },
        });
        state.token = loginRes.access_token;
        const me = await api("/auth/me");
        persistAuthSession(loginRes.access_token, me, true);
        $("form-signup").reset();
        toast("Account created & remembered on this device!", "success");
        navigateTo("screen-home", { resetHistory: true });
      } catch (err) {
        toast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });

    // Home Main Action Buttons
    $("btn-go-emergency").addEventListener("click", () => navigateTo("screen-ask-step1"));
    $("btn-go-donate").addEventListener("click", () => navigateTo("screen-donate"));

    // Emergency Step 1 -> Search 7km Blood Banks First
    $("form-emergency-step1").addEventListener("submit", async (e) => {
      e.preventDefault();
      state.emergencyDraft.blood_group = $("em-blood-group").value;
      state.emergencyDraft.units_needed = parseInt($("em-packs").value, 10) || 1;
      state.emergencyDraft.patient_sex = $("em-sex").value;
      state.emergencyDraft.patient_age = parseInt($("em-age").value, 10) || 24;
      state.emergencyDraft.contact_phone = $("em-phone").value.trim();
      state.phone = state.emergencyDraft.contact_phone;
      localStorage.setItem(STORAGE_PHONE, state.phone);

      try {
        navigateTo("screen-bank-results");
        await run7kmBloodBankSearch();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Red Button below Rotating Questions -> Go to Next Page (Generated Message + 5km Donor Search)
    $("btn-escalate-to-donors-page").addEventListener("click", () => {
      prepareGeneratedEmergencyMessage();
      navigateTo("screen-donor-message");
    });

    // Search Compatible Donors Within 5 km (Donors ONLY, NOT banks)
    $("btn-search-5km-donors").addEventListener("click", async () => {
      try {
        await search5kmCompatibleDonors();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Choose 5km Donor -> Send to WhatsApp
    $("donors-5km-list").addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-choose-donor]");
      if (!btn) return;
      const donorId = parseInt(btn.getAttribute("data-choose-donor"), 10);
      btn.disabled = true;
      try {
        await chooseDonorAndOpenWhatsApp(donorId);
      } catch (err) {
        toast(err.message, "error");
        btn.disabled = false;
      }
    });

    // Blood Accepted Button -> Terminate Live Location Sharing Immediately
    $("btn-blood-accepted-end").addEventListener("click", async () => {
      if (!state.activeRequestId) return;
      try {
        const res = await api("/api/hub/complete-blood-accepted", {
          method: "POST",
          auth: false,
          body: { request_id: state.activeRequestId },
        });
        toast(res.message, "success");
        await refreshLiveSessionView(state.activeRequestId);
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Donor Deep-Link Accept / Decline Buttons
    async function submitDonorDecision(decision) {
      if (!state.respondParams) return;
      try {
        const updated = await api("/api/hub/donor-decision", {
          method: "POST",
          auth: false,
          body: {
            request_id: state.respondParams.requestId,
            donor_id: state.respondParams.donorId,
            decision,
          },
        });
        state.activeRequestId = updated.request_id;
        localStorage.setItem(STORAGE_ACTIVE_REQ, String(updated.request_id));
        window.history.replaceState({}, "", "/");
        toast(
          decision === "accept"
            ? "Accepted! Live location is now shared with the requester."
            : "Request declined.",
          decision === "accept" ? "success" : "info"
        );
        navigateTo("screen-live-session", { resetHistory: true });
        await refreshLiveSessionView(updated.request_id);
      } catch (err) {
        toast(err.message, "error");
      }
    }

    $("btn-donor-accept").addEventListener("click", () => submitDonorDecision("accept"));
    $("btn-donor-decline").addEventListener("click", () => submitDonorDecision("decline"));

    // Donate Screen: Register Donor & Quick Accept/Decline
    $("form-donate-register").addEventListener("submit", async (e) => {
      e.preventDefault();
      const coords = state.coords || { latitude: 12.9716, longitude: 77.5946 };
      try {
        const res = await api("/api/hub/donate-register", {
          method: "POST",
          auth: false,
          body: {
            name: $("dn-name").value.trim(),
            phone: $("dn-phone").value.trim(),
            blood_group: $("dn-group").value,
            sex: $("dn-sex").value,
            dob: $("dn-dob").value,
            weight_kg: parseFloat($("dn-weight").value),
            latitude: coords.latitude,
            longitude: coords.longitude,
          },
        });
        toast(`${res.name} (${res.blood_group}) saved to 5 km donor network!`, "success");
        await loadDonateScreen();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("donate-incoming-list").addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-quick-decision]");
      if (!btn) return;
      const decision = btn.getAttribute("data-quick-decision");
      const reqId = parseInt(btn.getAttribute("data-req"), 10);
      const donorId = parseInt(btn.getAttribute("data-donor"), 10);
      try {
        await api("/api/hub/donor-decision", {
          method: "POST",
          auth: false,
          body: { request_id: reqId, donor_id: donorId, decision },
        });
        state.activeRequestId = reqId;
        localStorage.setItem(STORAGE_ACTIVE_REQ, String(reqId));
        if (decision === "accept") {
          toast("Accepted! Sharing live location with requester.", "success");
          navigateTo("screen-live-session");
          await refreshLiveSessionView(reqId);
        } else {
          toast("Declined request.", "info");
          await loadDonateScreen();
        }
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Settings -> Generate Fake Demo Data around User's Live GPS
    $("btn-run-demo-seed").addEventListener("click", async () => {
      const coords = state.coords || { latitude: 12.9716, longitude: 77.5946 };
      try {
        const res = await api("/api/hub/generate-demo", {
          method: "POST",
          auth: false,
          body: {
            mode: "add_batch",
            latitude: coords.latitude,
            longitude: coords.longitude,
            include_nearby_bank: $("demo-include-bank").checked,
          },
        });
        toast(res.message, "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Settings -> Submit Issue Report
    $("form-issue-report").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("/api/hub/issues", {
          method: "POST",
          auth: false,
          body: {
            reporter_name: state.user ? state.user.name : "Mobile User",
            description: $("issue-text").value.trim(),
          },
        });
        $("issue-text").value = "";
        toast("Thank you! Your issue has been saved.", "success");
        await loadIssuesHistory();
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  /* -------------------- Initial App Bootstrap -------------------- */
  async function init() {
    applyTheme(localStorage.getItem(STORAGE_THEME) || "light");
    setupLongDragPullToRefresh();
    bindEvents();

    // Check if opened via WhatsApp Donor Accept/Decline link: `/?respond=<req>&donor=<donor>`
    const params = new URLSearchParams(window.location.search);
    const respReq = Number(params.get("respond"));
    const respDonor = Number(params.get("donor"));
    if (respReq > 0 && respDonor > 0) {
      await openDonorRespondDeepLink(respReq, respDonor);
      return;
    }

    // Remembered user session restore + mandatory location check
    if (state.token && state.user) {
      try {
        const verified = await api("/auth/me");
        state.user = verified;
        localStorage.setItem(STORAGE_USER, JSON.stringify(verified));
        try {
          await requestMandatoryLocation();
          navigateTo("screen-home", { resetHistory: true });
          return;
        } catch (_locRefused) {
          exitForLocationRefusal();
          return;
        }
      } catch (_expired) {
        clearAuthSession(false);
      }
    }

    navigateTo("screen-auth", { resetHistory: true });
  }

  document.addEventListener("DOMContentLoaded", init);
})();
