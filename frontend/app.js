/* Blood Donor Match — Frontend Application Controller */
(function () {
  "use strict";

  const TOKEN_KEY = "bdm_access_token";

  const state = {
    token: localStorage.getItem(TOKEN_KEY) || null,
    user: null,
    donorProfile: null,
    hospitalProfile: null,
    hospitalRequests: [],
    selectedRequestId: null,
    donorMap: null,
    donorMarker: null,
    hospitalMap: null,
    hospitalLayerGroup: null,
  };

  /* -------------------- Utilities -------------------- */
  function $(id) {
    return document.getElementById(id);
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function toast(message, kind = "info") {
    const container = $("toast-container");
    if (!container) return;
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 4200);
  }

  function extractErrorMessage(payload, status) {
    if (!payload) return `Request failed (HTTP ${status})`;
    if (typeof payload.detail === "string") return payload.detail;
    if (Array.isArray(payload.detail) && payload.detail.length > 0) {
      return payload.detail
        .map((item) => {
          const field = Array.isArray(item.loc) ? item.loc[item.loc.length - 1] : "";
          const msg = String(item.msg || "Invalid value").replace(/^Value error,\s*/i, "");
          return field && field !== "body" ? `${field}: ${msg}` : msg;
        })
        .join(" | ");
    }
    return `Request failed (HTTP ${status})`;
  }

  async function api(path, options = {}) {
    const headers = Object.assign({ Accept: "application/json" }, options.headers || {});
    if (options.body && !(options.body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
    }
    if (state.token) {
      headers["Authorization"] = `Bearer ${state.token}`;
    }

    const res = await fetch(path, {
      method: options.method || "GET",
      headers,
      body: options.body ? JSON.stringify(options.body) : undefined,
    });

    let data = null;
    const contentType = res.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      data = await res.json();
    }

    if (!res.ok) {
      if (res.status === 401 && state.token && path !== "/auth/login") {
        clearSession();
        renderActiveView();
      }
      const err = new Error(extractErrorMessage(data, res.status));
      err.status = res.status;
      throw err;
    }
    return data;
  }

  function saveToken(token) {
    state.token = token;
    localStorage.setItem(TOKEN_KEY, token);
  }

  function clearSession() {
    state.token = null;
    state.user = null;
    state.donorProfile = null;
    state.hospitalProfile = null;
    state.hospitalRequests = [];
    state.selectedRequestId = null;
    localStorage.removeItem(TOKEN_KEY);
  }

  /* -------------------- Health Check -------------------- */
  async function checkApiHealth() {
    const pill = $("api-status-pill");
    const label = $("api-status-text");
    try {
      const health = await api("/health");
      pill.classList.remove("offline");
      label.textContent = health.status === "ok" ? "API & SQLite Connected" : "Degraded";
    } catch (_err) {
      pill.classList.add("offline");
      label.textContent = "API Offline";
    }
  }

  /* -------------------- View Switching -------------------- */
  function renderActiveView() {
    const authView = $("view-auth");
    const donorView = $("view-donor");
    const hospitalView = $("view-hospital");
    const adminView = $("view-admin");
    const navUser = $("nav-user-area");

    authView.classList.add("hidden");
    donorView.classList.add("hidden");
    hospitalView.classList.add("hidden");
    adminView.classList.add("hidden");

    if (!state.user) {
      navUser.classList.add("hidden");
      authView.classList.remove("hidden");
      return;
    }

    navUser.classList.remove("hidden");
    $("nav-user-name").textContent = state.user.name;
    $("nav-user-role").textContent = state.user.role;

    if (state.user.role === "donor") {
      donorView.classList.remove("hidden");
      setTimeout(() => initDonorMap(), 60);
      loadDonorDashboard();
    } else if (state.user.role === "hospital") {
      hospitalView.classList.remove("hidden");
      setTimeout(() => initHospitalMap(), 60);
      loadHospitalDashboard();
    } else {
      adminView.classList.remove("hidden");
    }
  }

  /* -------------------- Leaflet Maps -------------------- */
  function initDonorMap() {
    if (typeof window.L === "undefined") return;
    const container = $("donor-map");
    if (!container) return;

    const lat = parseFloat($("donor-lat").value) || 12.9716;
    const lon = parseFloat($("donor-lon").value) || 77.5946;

    if (!state.donorMap) {
      state.donorMap = window.L.map("donor-map").setView([lat, lon], 13);
      window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: "&copy; OpenStreetMap",
      }).addTo(state.donorMap);

      state.donorMarker = window.L.marker([lat, lon]).addTo(state.donorMap);

      state.donorMap.on("click", (e) => {
        const clat = Number(e.latlng.lat.toFixed(6));
        const clon = Number(e.latlng.lng.toFixed(6));
        $("donor-lat").value = clat;
        $("donor-lon").value = clon;
        state.donorMarker.setLatLng([clat, clon]);
      });
    } else {
      state.donorMap.invalidateSize();
      state.donorMarker.setLatLng([lat, lon]);
      state.donorMap.setView([lat, lon], 13);
    }
  }

  function initHospitalMap() {
    if (typeof window.L === "undefined") return;
    const container = $("hospital-map");
    if (!container) return;

    const lat = parseFloat($("hospital-lat").value) || 12.9716;
    const lon = parseFloat($("hospital-lon").value) || 77.5946;

    if (!state.hospitalMap) {
      state.hospitalMap = window.L.map("hospital-map").setView([lat, lon], 12);
      window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: "&copy; OpenStreetMap",
      }).addTo(state.hospitalMap);
      state.hospitalLayerGroup = window.L.layerGroup().addTo(state.hospitalMap);

      state.hospitalMap.on("click", (e) => {
        $("hospital-lat").value = Number(e.latlng.lat.toFixed(6));
        $("hospital-lon").value = Number(e.latlng.lng.toFixed(6));
        toast("Coordinates updated from map click. Click 'Save Hospital Profile' to persist.", "info");
      });
    } else {
      state.hospitalMap.invalidateSize();
    }
  }

  function plotHospitalMatchesOnMap(reqSummary, matches) {
    if (!state.hospitalMap || !state.hospitalLayerGroup || typeof window.L === "undefined") return;
    state.hospitalLayerGroup.clearLayers();

    const center = [reqSummary.latitude, reqSummary.longitude];

    // Radius circle
    window.L.circle(center, {
      radius: reqSummary.effective_radius_km * 1000,
      color: "#dc2626",
      weight: 2,
      fillColor: "#fecaca",
      fillOpacity: 0.16,
    }).addTo(state.hospitalLayerGroup);

    // Hospital center marker
    window.L.circleMarker(center, {
      radius: 10,
      color: "#991b1b",
      fillColor: "#dc2626",
      fillOpacity: 1,
      weight: 3,
    })
      .bindPopup(
        `<strong>${escapeHtml(reqSummary.hospital_name)}</strong><br/>Need: ${escapeHtml(reqSummary.blood_group)} (${reqSummary.units_fulfilled}/${reqSummary.units_needed} units)`
      )
      .addTo(state.hospitalLayerGroup);

    // Donor markers
    matches.forEach((m) => {
      const color =
        m.status === "accepted"
          ? "#059669"
          : m.status === "notified"
          ? "#d97706"
          : "#64748b";
      const label =
        m.status === "accepted" && m.donor_name
          ? `<strong>${escapeHtml(m.donor_name)}</strong> (${escapeHtml(m.blood_group)})<br/>Phone: ${escapeHtml(m.donor_phone)}<br/>${m.distance_km} km · Exact location`
          : `<strong>Donor #${m.donor_id}</strong> (${escapeHtml(m.blood_group)})<br/>Status: ${escapeHtml(m.status)}<br/>~${m.distance_km} km · Approximate locality`;

      window.L.circleMarker([m.latitude, m.longitude], {
        radius: 8,
        color: "#ffffff",
        weight: 2,
        fillColor: color,
        fillOpacity: 0.92,
      })
        .bindPopup(label)
        .addTo(state.hospitalLayerGroup);
    });

    state.hospitalMap.setView(center, reqSummary.effective_radius_km > 12 ? 11 : 12);
  }

  /* -------------------- Donor Portal Logic -------------------- */
  async function loadDonorDashboard() {
    try {
      const profile = await api("/donors/me");
      state.donorProfile = profile;
      populateDonorForm(profile);
      await Promise.all([loadDonorEligibility(), loadDonorInbox()]);
    } catch (err) {
      if (err.status === 404) {
        state.donorProfile = null;
        $("btn-toggle-availability").classList.add("hidden");
        $("donor-eligibility-box").className = "empty-state";
        $("donor-eligibility-box").textContent =
          "Welcome! Save your donor profile on the right so we can check your eligibility and match nearby urgent hospital requests.";
        $("donor-inbox-list").innerHTML =
          '<div class="empty-state">Save your donor profile first to receive matched urgent requests.</div>';
      } else {
        toast(err.message, "error");
      }
    }
  }

  function populateDonorForm(p) {
    $("donor-blood-group").value = p.blood_group;
    $("donor-sex").value = p.sex;
    $("donor-dob").value = p.dob;
    $("donor-weight").value = p.weight_kg;
    $("donor-lat").value = p.latitude;
    $("donor-lon").value = p.longitude;
    $("donor-last-donation").value = p.last_donation_date || "";
    $("donor-deferred-until").value = p.deferred_until || "";
    $("donor-available").checked = Boolean(p.available);

    const toggleBtn = $("btn-toggle-availability");
    toggleBtn.classList.remove("hidden");
    toggleBtn.textContent = p.available ? "Pause Availability" : "Resume Availability";

    if (state.donorMap && state.donorMarker) {
      state.donorMarker.setLatLng([p.latitude, p.longitude]);
      state.donorMap.setView([p.latitude, p.longitude], 13);
    }
  }

  async function loadDonorEligibility() {
    const box = $("donor-eligibility-box");
    const elig = await api("/donors/me/eligibility");
    if (elig.eligible) {
      box.className = "eligibility-banner eligible";
      box.innerHTML = `
        <div class="eligibility-title">✓ Eligible to Donate Today (${escapeHtml(elig.checked_on)})</div>
        <div style="font-size:0.86rem;">
          Alert status: <strong>${elig.available ? "Active — receiving urgent requests" : "Paused — availability disabled"}</strong>
        </div>
        <p class="disclaimer-text">${escapeHtml(elig.disclaimer)}</p>
      `;
    } else {
      const reasonsHtml = elig.reasons.map((r) => `<li>${escapeHtml(r)}</li>`).join("");
      box.className = "eligibility-banner ineligible";
      box.innerHTML = `
        <div class="eligibility-title">⏳ Temporarily Ineligible (${escapeHtml(elig.checked_on)})</div>
        <ul class="reason-list">${reasonsHtml}</ul>
        ${elig.next_eligible_date ? `<div style="font-size:0.84rem;font-weight:600;">Next eligible date: ${escapeHtml(elig.next_eligible_date)}</div>` : ""}
        <p class="disclaimer-text">${escapeHtml(elig.disclaimer)}</p>
      `;
    }
  }

  async function loadDonorInbox() {
    const container = $("donor-inbox-list");
    const items = await api("/donors/me/inbox");
    if (!items.length) {
      container.innerHTML =
        '<div class="empty-state">No open blood requests currently matched to your profile. Keep your availability enabled!</div>';
      return;
    }

    container.innerHTML = items
      .map((item) => {
        const pct = Math.min(100, Math.round((item.units_fulfilled / item.units_needed) * 100));
        let actions = "";
        if (item.request_status === "open") {
          if (item.my_status === "accepted") {
            actions = `<button type="button" class="btn btn-ghost btn-sm" data-respond="${item.request_id}" data-action="cancel">Cancel Commitment</button>`;
          } else {
            actions = `
              <button type="button" class="btn btn-success btn-sm" data-respond="${item.request_id}" data-action="accept">Accept &amp; Commit</button>
              ${item.my_status !== "declined" ? `<button type="button" class="btn btn-ghost btn-sm" data-respond="${item.request_id}" data-action="decline">Decline</button>` : ""}
            `;
          }
        }

        return `
          <div class="request-item">
            <div class="request-item-top">
              <div>
                <span class="badge badge-blood">${escapeHtml(item.blood_group_needed)}</span>
                <strong style="margin-left:0.45rem;">${escapeHtml(item.hospital_name)}</strong>
              </div>
              <div>
                <span class="badge badge-${escapeHtml(item.urgency)}">${escapeHtml(item.urgency.toUpperCase())}</span>
                <span class="badge badge-${escapeHtml(item.my_status)}">${escapeHtml(item.my_status)}</span>
              </div>
            </div>
            <div class="request-meta">
              <span>📍 <strong>${item.distance_km} km</strong> away</span>
              <span>🩸 <strong>${item.units_fulfilled} / ${item.units_needed}</strong> units fulfilled</span>
              <span>Request: <strong>${escapeHtml(item.request_status)}</strong></span>
            </div>
            <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
            <div class="action-row">${actions}</div>
          </div>
        `;
      })
      .join("");
  }

  /* -------------------- Hospital Portal Logic -------------------- */
  async function loadHospitalDashboard() {
    try {
      const hosp = await api("/hospitals/me");
      state.hospitalProfile = hosp;
      $("hospital-name").value = hosp.name;
      $("hospital-lat").value = hosp.latitude;
      $("hospital-lon").value = hosp.longitude;

      const badge = $("hospital-verified-badge");
      badge.classList.remove("hidden");
      badge.className = `badge ${hosp.verified ? "badge-accepted" : "badge-open"}`;
      badge.textContent = hosp.verified ? "Verified Hospital" : "Pending Admin Verification";

      if (state.hospitalMap) {
        state.hospitalMap.setView([hosp.latitude, hosp.longitude], 12);
      }
      await loadHospitalRequests();
    } catch (err) {
      if (err.status === 404) {
        state.hospitalProfile = null;
        $("hospital-verified-badge").classList.add("hidden");
        $("hospital-requests-list").innerHTML =
          '<div class="empty-state">Save your hospital name and coordinates above before posting urgent blood requests.</div>';
      } else {
        toast(err.message, "error");
      }
    }
  }

  async function loadHospitalRequests() {
    const listEl = $("hospital-requests-list");
    const requests = await api("/requests");
    state.hospitalRequests = requests;

    if (!requests.length) {
      listEl.innerHTML =
        '<div class="empty-state">No blood requests posted yet. Use the form above to post an urgent request.</div>';
      $("matches-detail-box").innerHTML =
        '<div class="empty-state">Post a blood request to view compatible nearby donors on the map.</div>';
      return;
    }

    if (!state.selectedRequestId || !requests.some((r) => r.id === state.selectedRequestId)) {
      state.selectedRequestId = requests[0].id;
    }

    listEl.innerHTML = requests
      .map((r) => {
        const pct = Math.min(100, Math.round((r.units_fulfilled / r.units_needed) * 100));
        const selected = r.id === state.selectedRequestId ? "selected" : "";
        return `
          <div class="request-item ${selected}">
            <div class="request-item-top">
              <div>
                <span class="badge badge-blood">${escapeHtml(r.blood_group)}</span>
                <strong style="margin-left:0.4rem;">Request #${r.id}</strong>
              </div>
              <div>
                <span class="badge badge-${escapeHtml(r.urgency)}">${escapeHtml(r.urgency.toUpperCase())}</span>
                <span class="badge badge-${escapeHtml(r.status)}">${escapeHtml(r.status)}</span>
              </div>
            </div>
            <div class="request-meta">
              <span>Matched: <strong>${r.matched_count}</strong></span>
              <span>Accepted: <strong>${r.accepted_count}</strong></span>
              <span>Units: <strong>${r.units_fulfilled}/${r.units_needed}</strong></span>
              <span>Radius: <strong>${r.effective_radius_km} km</strong></span>
            </div>
            <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
            <div class="action-row">
              <button type="button" class="btn btn-secondary btn-sm" data-inspect-req="${r.id}">View Matches &amp; Map</button>
              ${
                r.status === "open"
                  ? `<button type="button" class="btn btn-success btn-sm" data-close-req="${r.id}" data-status="fulfilled">Mark Fulfilled</button>
                     <button type="button" class="btn btn-ghost btn-sm" data-close-req="${r.id}" data-status="closed">Close</button>`
                  : ""
              }
            </div>
          </div>
        `;
      })
      .join("");

    await inspectRequestMatches(state.selectedRequestId);
  }

  async function inspectRequestMatches(requestId) {
    state.selectedRequestId = requestId;
    const detail = await api(`/requests/${requestId}/matches`);
    const req = detail.request;
    const matches = detail.matches;

    $("matches-panel-title").textContent = `Request #${req.id} (${req.blood_group}) — ${matches.length} Matched Donors`;
    plotHospitalMatchesOnMap(req, matches);

    const box = $("matches-detail-box");
    if (!matches.length) {
      box.innerHTML =
        '<div class="empty-state">No compatible, eligible donors were found within 25 km for this blood group right now.</div>';
      return;
    }

    const rows = matches
      .map((m) => {
        const contact =
          m.status === "accepted" && m.donor_name
            ? `<strong>${escapeHtml(m.donor_name)}</strong><br/><span style="color:#059669;font-weight:600;">${escapeHtml(m.donor_phone)}</span>`
            : `<span style="color:#64748b;">Hidden until donor accepts</span>`;

        return `
          <tr>
            <td><span class="badge badge-blood">${escapeHtml(m.blood_group)}</span></td>
            <td><strong>${m.distance_km} km</strong> <small style="color:#64748b;">(${escapeHtml(m.location_precision)})</small></td>
            <td><span class="badge badge-${escapeHtml(m.status)}">${escapeHtml(m.status)}</span></td>
            <td>${contact}</td>
          </tr>
        `;
      })
      .join("");

    box.innerHTML = `
      <div class="matches-table-wrap">
        <table class="matches-table">
          <thead>
            <tr>
              <th>Group</th>
              <th>Distance</th>
              <th>Response</th>
              <th>Donor Contact (Privacy Protected)</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    `;
  }

  /* -------------------- Event Listeners -------------------- */
  function setupEventListeners() {
    // Auth Tabs
    $("tab-login").addEventListener("click", () => {
      $("tab-login").classList.add("active");
      $("tab-register").classList.remove("active");
      $("form-login").classList.remove("hidden");
      $("form-register").classList.add("hidden");
    });

    $("tab-register").addEventListener("click", () => {
      $("tab-register").classList.add("active");
      $("tab-login").classList.remove("active");
      $("form-register").classList.remove("hidden");
      $("form-login").classList.add("hidden");
    });

    // Live Password Rule Indicator
    $("reg-password").addEventListener("input", (e) => {
      const val = e.target.value || "";
      const checks = {
        len: val.length >= 10 && val.length <= 128,
        upper: /[A-Z]/.test(val),
        lower: /[a-z]/.test(val),
        digit: /[0-9]/.test(val),
        special: /[^A-Za-z0-9\s]/.test(val),
      };
      document.querySelectorAll("#pw-rules li").forEach((li) => {
        const key = li.getAttribute("data-rule");
        li.classList.toggle("ok", Boolean(checks[key]));
      });
    });

    // Login Submit
    $("form-login").addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = $("btn-login-submit");
      btn.disabled = true;
      try {
        const res = await api("/auth/login", {
          method: "POST",
          body: {
            email: $("login-email").value.trim(),
            password: $("login-password").value,
          },
        });
        saveToken(res.access_token);
        state.user = await api("/auth/me");
        $("login-password").value = "";
        toast(`Signed in as ${state.user.name}`, "success");
        renderActiveView();
      } catch (err) {
        toast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });

    // Register Submit
    $("form-register").addEventListener("submit", async (e) => {
      e.preventDefault();
      const btn = $("btn-register-submit");
      btn.disabled = true;
      const email = $("reg-email").value.trim();
      const password = $("reg-password").value;
      try {
        await api("/auth/register", {
          method: "POST",
          body: {
            name: $("reg-name").value.trim(),
            email,
            phone: $("reg-phone").value.trim(),
            password,
            confirm_password: $("reg-confirm").value,
            role: $("reg-role").value,
          },
        });
        const loginRes = await api("/auth/login", {
          method: "POST",
          body: { email, password },
        });
        saveToken(loginRes.access_token);
        state.user = await api("/auth/me");
        $("form-register").reset();
        toast("Account created! Complete your profile to get started.", "success");
        renderActiveView();
      } catch (err) {
        toast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });

    // Demo Quick Launchers
    async function launchDemoRole(kind) {
      try {
        toast("Preparing demo dataset...", "info");
        const demo = await api("/demo/seed", { method: "POST" });
        const email = kind === "hospital" ? demo.demo_hospital_email : demo.demo_donor_email;
        const loginRes = await api("/auth/login", {
          method: "POST",
          body: { email, password: demo.demo_password },
        });
        saveToken(loginRes.access_token);
        state.user = await api("/auth/me");
        toast(`Signed into Demo ${kind === "hospital" ? "Hospital" : "Donor"} account!`, "success");
        renderActiveView();
      } catch (err) {
        toast(err.message, "error");
      }
    }

    $("btn-demo-hospital").addEventListener("click", () => launchDemoRole("hospital"));
    $("btn-demo-donor").addEventListener("click", () => launchDemoRole("donor"));

    // Logout
    $("btn-logout").addEventListener("click", async () => {
      try {
        if (state.token) {
          await api("/auth/logout", { method: "POST" });
        }
      } catch (_err) {
        // Ignore already-expired session errors during sign-out
      } finally {
        clearSession();
        toast("Signed out cleanly.", "info");
        renderActiveView();
      }
    });

    // Preset Coordinates & GPS
    document.querySelectorAll(".preset-loc").forEach((btn) => {
      btn.addEventListener("click", () => {
        const target = btn.getAttribute("data-target");
        const lat = parseFloat(btn.getAttribute("data-lat"));
        const lon = parseFloat(btn.getAttribute("data-lon"));
        $(`${target}-lat`).value = lat;
        $(`${target}-lon`).value = lon;
        if (target === "donor" && state.donorMap && state.donorMarker) {
          state.donorMarker.setLatLng([lat, lon]);
          state.donorMap.setView([lat, lon], 13);
        } else if (target === "hospital" && state.hospitalMap) {
          state.hospitalMap.setView([lat, lon], 13);
        }
      });
    });

    function useBrowserGps(target) {
      if (!navigator.geolocation) {
        toast("Geolocation is not supported by this browser.", "error");
        return;
      }
      navigator.geolocation.getCurrentPosition(
        (pos) => {
          const lat = Number(pos.coords.latitude.toFixed(6));
          const lon = Number(pos.coords.longitude.toFixed(6));
          $(`${target}-lat`).value = lat;
          $(`${target}-lon`).value = lon;
          if (target === "donor" && state.donorMap && state.donorMarker) {
            state.donorMarker.setLatLng([lat, lon]);
            state.donorMap.setView([lat, lon], 14);
          } else if (target === "hospital" && state.hospitalMap) {
            state.hospitalMap.setView([lat, lon], 14);
          }
          toast("GPS coordinates captured!", "success");
        },
        () => toast("Could not access browser GPS. Click on the map or pick an area instead.", "error")
      );
    }

    $("btn-donor-gps").addEventListener("click", () => useBrowserGps("donor"));
    $("btn-hospital-gps").addEventListener("click", () => useBrowserGps("hospital"));

    // Save Donor Profile
    $("form-donor-profile").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const body = {
          blood_group: $("donor-blood-group").value,
          sex: $("donor-sex").value,
          dob: $("donor-dob").value,
          weight_kg: parseFloat($("donor-weight").value),
          latitude: parseFloat($("donor-lat").value),
          longitude: parseFloat($("donor-lon").value),
          last_donation_date: $("donor-last-donation").value || null,
          deferred_until: $("donor-deferred-until").value || null,
          available: $("donor-available").checked,
        };
        const saved = await api("/donors/me", { method: "PUT", body });
        state.donorProfile = saved;
        populateDonorForm(saved);
        await Promise.all([loadDonorEligibility(), loadDonorInbox()]);
        toast("Donor profile saved!", "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Toggle Donor Availability
    $("btn-toggle-availability").addEventListener("click", async () => {
      if (!state.donorProfile) return;
      try {
        const updated = await api("/donors/me/availability", {
          method: "PATCH",
          body: { available: !state.donorProfile.available },
        });
        state.donorProfile = updated;
        populateDonorForm(updated);
        await loadDonorEligibility();
        toast(`Availability ${updated.available ? "enabled" : "paused"}.`, "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("btn-refresh-inbox").addEventListener("click", () => {
      if (state.donorProfile) loadDonorInbox();
    });

    // Donor Inbox Accept / Decline / Cancel Delegation
    $("donor-inbox-list").addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-respond]");
      if (!btn) return;
      const reqId = btn.getAttribute("data-respond");
      const action = btn.getAttribute("data-action");
      btn.disabled = true;
      try {
        await api(`/requests/${reqId}/respond`, {
          method: "POST",
          body: { action },
        });
        toast(`Request #${reqId}: response '${action}' recorded.`, "success");
        await loadDonorInbox();
      } catch (err) {
        toast(err.message, "error");
        btn.disabled = false;
      }
    });

    // Save Hospital Profile
    $("form-hospital-profile").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const saved = await api("/hospitals/me", {
          method: "PUT",
          body: {
            name: $("hospital-name").value.trim(),
            latitude: parseFloat($("hospital-lat").value),
            longitude: parseFloat($("hospital-lon").value),
          },
        });
        state.hospitalProfile = saved;
        toast("Hospital profile saved!", "success");
        await loadHospitalDashboard();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Create Urgent Blood Request
    $("form-create-request").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const created = await api("/requests", {
          method: "POST",
          body: {
            blood_group: $("req-blood-group").value,
            units_needed: parseInt($("req-units").value, 10),
            urgency: $("req-urgency").value,
            radius_km: parseFloat($("req-radius").value),
          },
        });
        state.selectedRequestId = created.id;
        const expandedMsg = created.radius_expanded
          ? ` (radius auto-expanded to ${created.effective_radius_km} km)`
          : "";
        toast(
          `Request #${created.id} posted! Notified ${created.matched_count} eligible donor(s)${expandedMsg}.`,
          "success"
        );
        await loadHospitalRequests();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("btn-refresh-requests").addEventListener("click", () => {
      if (state.hospitalProfile) loadHospitalRequests();
    });

    // Hospital Request Actions Delegation
    $("hospital-requests-list").addEventListener("click", async (e) => {
      const inspectBtn = e.target.closest("[data-inspect-req]");
      if (inspectBtn) {
        const id = parseInt(inspectBtn.getAttribute("data-inspect-req"), 10);
        state.selectedRequestId = id;
        await loadHospitalRequests();
        return;
      }

      const closeBtn = e.target.closest("[data-close-req]");
      if (closeBtn) {
        const id = parseInt(closeBtn.getAttribute("data-close-req"), 10);
        const newStatus = closeBtn.getAttribute("data-status");
        try {
          await api(`/requests/${id}`, {
            method: "PATCH",
            body: { status: newStatus },
          });
          toast(`Request #${id} marked ${newStatus}.`, "success");
          await loadHospitalRequests();
        } catch (err) {
          toast(err.message, "error");
        }
      }
    });
  }

  /* -------------------- Bootstrap -------------------- */
  async function init() {
    setupEventListeners();
    checkApiHealth();

    if (state.token) {
      try {
        state.user = await api("/auth/me");
      } catch (_err) {
        clearSession();
      }
    }
    renderActiveView();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
