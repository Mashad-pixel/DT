/* Blood Donor Match — Unified Interactive Website Controller */
(function () {
  "use strict";

  const TOKEN_KEY = "bdm_access_token";

  const state = {
    activeTab: "search",
    requests: [],
    donors: [],
    lastRegisteredDonorId: null,
    token: localStorage.getItem(TOKEN_KEY) || null,
    authUser: null,
    maps: {
      search: null,
      searchLayer: null,
      ask: null,
      askMarker: null,
      qd: null,
      qdMarker: null,
    },
  };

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
    setTimeout(() => el.remove(), 4400);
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
    if (options.body) {
      headers["Content-Type"] = "application/json";
    }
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
      const err = new Error(extractErrorMessage(data, res.status));
      err.status = res.status;
      throw err;
    }
    return data;
  }

  /* -------------------- Tab Switching -------------------- */
  function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".nav-tab").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-tab") === tabName);
    });
    ["search", "ask", "donate", "directory", "account"].forEach((name) => {
      const panel = $(`panel-${name}`);
      if (panel) panel.classList.toggle("hidden", name !== tabName);
    });

    setTimeout(() => {
      if (tabName === "search") initSearchMap();
      if (tabName === "ask") initPickerMap("ask");
      if (tabName === "donate") initPickerMap("qd");
    }, 60);
  }

  /* -------------------- Leaflet Map Helpers -------------------- */
  function initSearchMap() {
    if (typeof window.L === "undefined") return;
    const lat = parseFloat($("search-lat").value) || 12.9716;
    const lon = parseFloat($("search-lon").value) || 77.5946;

    if (!state.maps.search) {
      state.maps.search = window.L.map("search-map").setView([lat, lon], 12);
      window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: "&copy; OpenStreetMap",
      }).addTo(state.maps.search);
      state.maps.searchLayer = window.L.layerGroup().addTo(state.maps.search);

      state.maps.search.on("click", (e) => {
        $("search-lat").value = Number(e.latlng.lat.toFixed(6));
        $("search-lon").value = Number(e.latlng.lng.toFixed(6));
        runNearestDonorSearch();
      });
    } else {
      state.maps.search.invalidateSize();
    }
  }

  function initPickerMap(prefix) {
    if (typeof window.L === "undefined") return;
    const lat = parseFloat($(`${prefix}-lat`).value) || 12.9716;
    const lon = parseFloat($(`${prefix}-lon`).value) || 77.5946;
    const markerKey = `${prefix}Marker`;

    if (!state.maps[prefix]) {
      state.maps[prefix] = window.L.map(`${prefix}-map`).setView([lat, lon], 13);
      window.L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: "&copy; OpenStreetMap",
      }).addTo(state.maps[prefix]);
      state.maps[markerKey] = window.L.marker([lat, lon]).addTo(state.maps[prefix]);

      state.maps[prefix].on("click", (e) => {
        const clat = Number(e.latlng.lat.toFixed(6));
        const clon = Number(e.latlng.lng.toFixed(6));
        $(`${prefix}-lat`).value = clat;
        $(`${prefix}-lon`).value = clon;
        state.maps[markerKey].setLatLng([clat, clon]);
      });
    } else {
      state.maps[prefix].invalidateSize();
      state.maps[markerKey].setLatLng([lat, lon]);
    }
  }

  /* -------------------- Overview Data & Rendering -------------------- */
  async function loadDonorDashboard() {
    return loadHubOverview();
  }

  async function loadHubOverview() {
    let overview = await api("/api/hub/overview", { auth: false });
    if (overview.stats.total_donors === 0) {
      await api("/api/hub/generate-demo", {
        method: "POST",
        body: { mode: "ensure" },
        auth: false,
      });
      overview = await api("/api/hub/overview", { auth: false });
    }

    state.requests = overview.requests;
    state.donors = overview.donors;

    $("kpi-total-donors").textContent = overview.stats.total_donors;
    $("kpi-eligible-donors").textContent = overview.stats.eligible_donors_today;
    $("kpi-open-requests").textContent = overview.stats.open_requests;
    $("kpi-units-needed").textContent = overview.stats.units_still_needed;
    $("kpi-units-fulfilled").textContent = overview.stats.units_fulfilled_total;
    $("dir-count-badge").textContent =
      overview.stats.total_donors + overview.requests.length;

    renderAskRequestsFeed();
    renderDonateOpenRequests();
    renderDirectoryTables();
  }

  /* -------------------- 1. Nearest Donor Search -------------------- */
  async function runNearestDonorSearch() {
    const group = $("search-blood-group").value;
    const radius = parseFloat($("search-radius").value) || 10;
    const lat = parseFloat($("search-lat").value) || 12.9716;
    const lon = parseFloat($("search-lon").value) || 77.5946;

    const url = `/api/hub/search-donors?blood_group=${encodeURIComponent(
      group
    )}&latitude=${lat}&longitude=${lon}&radius_km=${radius}&auto_expand=true`;
    const result = await api(url, { auth: false });

    $("search-compat-pill").textContent = `Compatible: ${result.compatible_donor_groups.join(", ")}`;
    $("search-results-heading").textContent = `${result.matched_donors.length} Nearest Eligible Donors (${group})`;

    const expBanner = $("search-expansion-banner");
    if (result.radius_expanded) {
      expBanner.classList.remove("hidden");
      expBanner.textContent = `Fewer than 5 eligible donors matched within ${result.requested_radius_km} km — search radius automatically expanded to ${result.effective_radius_km} km.`;
    } else {
      expBanner.classList.add("hidden");
    }

    // Matched Donors List
    const matchedEl = $("search-matched-list");
    if (!result.matched_donors.length) {
      matchedEl.innerHTML =
        '<div class="empty-state">No eligible compatible donors found within this radius. Click "+ Generate Fake Demo Users" above or expand radius to 50 km.</div>';
    } else {
      matchedEl.innerHTML = result.matched_donors
        .map(
          (d, idx) => `
          <div class="list-card">
            <div class="list-card-top">
              <div>
                <span class="badge badge-blood">${escapeHtml(d.blood_group)}</span>
                <strong style="margin-left:0.45rem;">#${idx + 1} ${escapeHtml(d.name)}</strong>
              </div>
              <span class="badge badge-eligible">${d.distance_km} km away</span>
            </div>
            <div class="meta-line">
              <span>📞 <strong>${escapeHtml(d.phone)}</strong></span>
              <span>${escapeHtml(d.sex)}, ${d.age} yrs, ${d.weight_kg} kg</span>
              <span>Last donated: <strong>${d.last_donation_date || "First-time donor"}</strong></span>
            </div>
          </div>
        `
        )
        .join("");
    }

    // Excluded Nearby Donors List
    const excludedEl = $("search-excluded-list");
    if (!result.excluded_nearby_donors.length) {
      excludedEl.innerHTML =
        '<div class="empty-state">All compatible donors inside this radius are eligible today!</div>';
    } else {
      excludedEl.innerHTML = result.excluded_nearby_donors
        .map(
          (d) => `
          <div class="list-card">
            <div class="list-card-top">
              <div>
                <span class="badge badge-blood">${escapeHtml(d.blood_group)}</span>
                <strong style="margin-left:0.45rem;">${escapeHtml(d.name)}</strong>
                <small style="color:#64748b;margin-left:0.35rem;">(${d.distance_km} km)</small>
              </div>
              <span class="badge badge-ineligible">Excluded</span>
            </div>
            <div style="font-size:0.8rem;color:#b45309;">
              ${d.reasons.map((r) => escapeHtml(r)).join(" • ")}
            </div>
          </div>
        `
        )
        .join("");
    }

    // Plot on Search Map
    initSearchMap();
    if (state.maps.search && state.maps.searchLayer && typeof window.L !== "undefined") {
      state.maps.searchLayer.clearLayers();
      const center = [lat, lon];

      window.L.circle(center, {
        radius: result.effective_radius_km * 1000,
        color: "#2563eb",
        weight: 2,
        fillColor: "#93c5fd",
        fillOpacity: 0.14,
      }).addTo(state.maps.searchLayer);

      // Open urgent requests in crimson
      state.requests
        .filter((r) => r.status === "open")
        .forEach((req) => {
          window.L.circleMarker([req.latitude, req.longitude], {
            radius: 7,
            color: "#991b1b",
            fillColor: "#dc2626",
            fillOpacity: 0.85,
            weight: 2,
          })
            .bindPopup(
              `<strong>Urgent Request: ${escapeHtml(req.blood_group)}</strong><br/>${escapeHtml(req.hospital_name)}<br/>Units: ${req.units_fulfilled}/${req.units_needed}`
            )
            .addTo(state.maps.searchLayer);
        });

      // Excluded donors in slate
      result.excluded_nearby_donors.forEach((d) => {
        window.L.circleMarker([d.latitude, d.longitude], {
          radius: 6,
          color: "#fff",
          fillColor: "#94a3b8",
          fillOpacity: 0.85,
          weight: 1.5,
        })
          .bindPopup(
            `<strong>${escapeHtml(d.name)} (${escapeHtml(d.blood_group)})</strong><br/>Excluded: ${escapeHtml(d.reasons.join("; "))}`
          )
          .addTo(state.maps.searchLayer);
      });

      // Eligible matched donors in emerald
      result.matched_donors.forEach((d) => {
        window.L.circleMarker([d.latitude, d.longitude], {
          radius: 8,
          color: "#ffffff",
          fillColor: "#059669",
          fillOpacity: 0.95,
          weight: 2,
        })
          .bindPopup(
            `<strong>${escapeHtml(d.name)} (${escapeHtml(d.blood_group)})</strong><br/>Eligible · ${d.distance_km} km<br/>Phone: ${escapeHtml(d.phone)}`
          )
          .addTo(state.maps.searchLayer);
      });

      // Search center pin
      window.L.circleMarker(center, {
        radius: 9,
        color: "#1e3a8a",
        fillColor: "#2563eb",
        fillOpacity: 1,
        weight: 3,
      })
        .bindPopup(`<strong>Search Location</strong><br/>Recipient: ${escapeHtml(group)}`)
        .addTo(state.maps.searchLayer);

      state.maps.search.setView(center, result.effective_radius_km > 15 ? 11 : 12);
    }
  }

  /* -------------------- 2. Ask for Blood Feed -------------------- */
  function renderAskRequestsFeed() {
    const feed = $("ask-requests-feed");
    if (!state.requests.length) {
      feed.innerHTML = '<div class="empty-state">No blood requests posted yet.</div>';
      return;
    }

    feed.innerHTML = state.requests
      .map((r) => {
        const pct = Math.min(100, Math.round((r.units_fulfilled / r.units_needed) * 100));
        return `
          <div class="list-card">
            <div class="list-card-top">
              <div>
                <span class="badge badge-blood">${escapeHtml(r.blood_group)}</span>
                <strong style="margin-left:0.45rem;">${escapeHtml(r.hospital_name)}</strong>
              </div>
              <div>
                <span class="badge badge-${escapeHtml(r.urgency)}">${escapeHtml(r.urgency.toUpperCase())}</span>
                <span class="badge badge-${escapeHtml(r.status)}">${escapeHtml(r.status)}</span>
              </div>
            </div>
            <div class="meta-line">
              <span>Units: <strong>${r.units_fulfilled}/${r.units_needed}</strong></span>
              <span>Matched nearby donors: <strong>${r.matched_count}</strong></span>
              <span>Compatible: ${escapeHtml(r.compatible_groups.join(", "))}</span>
            </div>
            <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
            <div style="display:flex;gap:0.5rem;flex-wrap:wrap;">
              <button type="button" class="btn btn-secondary btn-sm" data-find-for-req="${r.id}">
                🔍 Show Nearest Donors on Map
              </button>
              ${
                r.status === "open"
                  ? `<button type="button" class="btn btn-success btn-sm" data-goto-donate="${r.id}">🩸 Fulfill / Donate</button>`
                  : ""
              }
            </div>
          </div>
        `;
      })
      .join("");
  }

  /* -------------------- 3. Donate Blood View -------------------- */
  function renderDonateOpenRequests() {
    const container = $("donate-open-requests");
    const openReqs = state.requests.filter((r) => r.status === "open");

    if (!openReqs.length) {
      container.innerHTML =
        '<div class="empty-state">All current blood requests are fulfilled! Post a new request in "Ask for Blood" or generate more demo requests.</div>';
      return;
    }

    const eligibleDonors = state.donors.filter((d) => d.eligible_today);

    container.innerHTML = openReqs
      .map((req) => {
        const pct = Math.min(100, Math.round((req.units_fulfilled / req.units_needed) * 100));
        const compatibleDonors = eligibleDonors.filter((d) =>
          req.compatible_groups.includes(d.blood_group)
        );

        let selectorHtml = "";
        if (!compatibleDonors.length) {
          selectorHtml = `<span style="font-size:0.8rem;color:#b45309;">No uncommitted eligible ${escapeHtml(req.compatible_groups.join("/"))} donors right now — register one on the right!</span>`;
        } else {
          const options = compatibleDonors
            .map((d) => {
              const selected = d.id === state.lastRegisteredDonorId ? "selected" : "";
              return `<option value="${d.id}" ${selected}>${escapeHtml(d.name)} (${escapeHtml(d.blood_group)}) — ${escapeHtml(d.phone)}</option>`;
            })
            .join("");
          selectorHtml = `
            <div class="donate-inline-row">
              <select id="donor-pick-${req.id}">${options}</select>
              <button type="button" class="btn btn-success btn-sm" data-fulfill-req="${req.id}">
                🩸 Donate 1 Unit
              </button>
            </div>
          `;
        }

        const acceptedNames = req.accepted_donors.length
          ? `<div style="font-size:0.78rem;color:#059669;margin-bottom:0.45rem;">✓ Donated by: ${req.accepted_donors
              .map((a) => `${escapeHtml(a.name)} (${escapeHtml(a.blood_group)})`)
              .join(", ")}</div>`
          : "";

        return `
          <div class="list-card">
            <div class="list-card-top">
              <div>
                <span class="badge badge-blood">${escapeHtml(req.blood_group)}</span>
                <strong style="margin-left:0.45rem;">${escapeHtml(req.hospital_name)}</strong>
              </div>
              <span class="badge badge-${escapeHtml(req.urgency)}">${escapeHtml(req.urgency.toUpperCase())}</span>
            </div>
            <div class="meta-line">
              <span>Needs: <strong>${req.units_fulfilled} / ${req.units_needed} units</strong></span>
              <span>Accepts: <strong>${escapeHtml(req.compatible_groups.join(", "))}</strong></span>
            </div>
            <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
            ${acceptedNames}
            ${selectorHtml}
          </div>
        `;
      })
      .join("");
  }

  /* -------------------- 4. Directory Tables -------------------- */
  function renderDirectoryTables() {
    const reqBody = $("dir-requests-tbody");
    reqBody.innerHTML = state.requests
      .map(
        (r) => `
        <tr>
          <td>#${r.id}</td>
          <td><strong>${escapeHtml(r.hospital_name)}</strong></td>
          <td><span class="badge badge-blood">${escapeHtml(r.blood_group)}</span></td>
          <td><span class="badge badge-${escapeHtml(r.urgency)}">${escapeHtml(r.urgency.toUpperCase())}</span></td>
          <td><strong>${r.units_fulfilled} / ${r.units_needed}</strong> units</td>
          <td>${r.matched_count} matched (${r.accepted_count} accepted)</td>
          <td><span class="badge badge-${escapeHtml(r.status)}">${escapeHtml(r.status)}</span></td>
        </tr>
      `
      )
      .join("");

    const groupFilter = $("dir-filter-group").value;
    const eligFilter = $("dir-filter-elig").value;

    const filteredDonors = state.donors.filter((d) => {
      if (groupFilter !== "ALL" && d.blood_group !== groupFilter) return false;
      if (eligFilter === "ELIGIBLE" && !d.eligible_today) return false;
      if (eligFilter === "INELIGIBLE" && d.eligible_today) return false;
      return true;
    });

    const donorBody = $("dir-donors-tbody");
    donorBody.innerHTML = filteredDonors
      .map((d) => {
        const statusHtml = d.eligible_today
          ? `<span class="badge badge-eligible">Eligible Today</span>`
          : `<span class="badge badge-ineligible">Ineligible</span> <small style="color:#64748b;">${escapeHtml(d.reasons.join(" "))}</small>`;

        return `
          <tr>
            <td><strong>${escapeHtml(d.name)}</strong></td>
            <td><span class="badge badge-blood">${escapeHtml(d.blood_group)}</span></td>
            <td>${escapeHtml(d.sex)}, ${d.age}y, ${d.weight_kg} kg</td>
            <td>${escapeHtml(d.phone)}</td>
            <td>${escapeHtml(d.last_donation_date || "Never")}</td>
            <td>${statusHtml}</td>
          </tr>
        `;
      })
      .join("");
  }

  /* -------------------- 5. JWT Session Panel -------------------- */
  async function refreshJwtAccountState() {
    if (!state.token) {
      $("jwt-logged-out").classList.remove("hidden");
      $("jwt-logged-in").classList.add("hidden");
      return;
    }
    try {
      const me = await api("/auth/me");
      state.authUser = me;
      $("jwt-logged-out").classList.add("hidden");
      $("jwt-logged-in").classList.remove("hidden");
      $("jwt-profile-box").innerHTML = `
        <strong>Authenticated via HS256 JWT + SQLite AuthSession</strong><br/>
        Name: ${escapeHtml(me.name)} · Email: ${escapeHtml(me.email)} · Role: <strong>${escapeHtml(me.role)}</strong>
      `;
    } catch (_err) {
      state.token = null;
      localStorage.removeItem(TOKEN_KEY);
      $("jwt-logged-out").classList.remove("hidden");
      $("jwt-logged-in").classList.add("hidden");
    }
  }

  /* -------------------- Event Listeners -------------------- */
  function bindEvents() {
    // Tab buttons
    document.querySelectorAll(".nav-tab").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.getAttribute("data-tab")));
    });

    // Generate Demo Users & Requests
    async function triggerGenerateDemo() {
      try {
        const res = await api("/api/hub/generate-demo", {
          method: "POST",
          body: { mode: "add_batch" },
          auth: false,
        });
        toast(res.message, "success");
        await loadHubOverview();
        await runNearestDonorSearch();
      } catch (err) {
        toast(err.message, "error");
      }
    }

    $("btn-generate-demo").addEventListener("click", triggerGenerateDemo);
    $("btn-dir-add-demo").addEventListener("click", triggerGenerateDemo);

    // Search Nearest Donors form
    $("form-search-donors").addEventListener("submit", (e) => {
      e.preventDefault();
      runNearestDonorSearch();
    });
    $("search-blood-group").addEventListener("change", runNearestDonorSearch);
    $("search-radius").addEventListener("change", runNearestDonorSearch);

    // Preset location buttons across all 3 forms
    document.querySelectorAll(".loc-preset").forEach((btn) => {
      btn.addEventListener("click", () => {
        const prefix = btn.getAttribute("data-prefix");
        const lat = parseFloat(btn.getAttribute("data-lat"));
        const lon = parseFloat(btn.getAttribute("data-lon"));
        $(`${prefix}-lat`).value = lat;
        $(`${prefix}-lon`).value = lon;

        if (prefix === "search") {
          runNearestDonorSearch();
        } else if (state.maps[prefix] && state.maps[`${prefix}Marker`]) {
          state.maps[`${prefix}Marker`].setLatLng([lat, lon]);
          state.maps[prefix].setView([lat, lon], 13);
        }
      });
    });

    // Browser GPS for Search
    $("btn-search-gps").addEventListener("click", () => {
      if (!navigator.geolocation) {
        toast("Browser GPS is unavailable.", "error");
        return;
      }
      navigator.geolocation.getCurrentPosition(
        (pos) => {
          $("search-lat").value = Number(pos.coords.latitude.toFixed(6));
          $("search-lon").value = Number(pos.coords.longitude.toFixed(6));
          toast("Updated search center to your GPS coordinates!", "success");
          runNearestDonorSearch();
        },
        () => toast("GPS permission declined — click anywhere on the map instead.", "error")
      );
    });

    // Ask for Blood Submit
    $("form-ask-blood").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const created = await api("/api/hub/ask-blood", {
          method: "POST",
          auth: false,
          body: {
            requester_name: $("ask-name").value.trim(),
            contact_phone: $("ask-phone").value.trim(),
            blood_group: $("ask-blood-group").value,
            units_needed: parseInt($("ask-units").value, 10),
            urgency: $("ask-urgency").value,
            radius_km: parseFloat($("ask-radius").value),
            latitude: parseFloat($("ask-lat").value),
            longitude: parseFloat($("ask-lon").value),
          },
        });
        toast(
          `Urgent ${created.blood_group} request posted! Matched ${created.matched_count} nearby eligible donor(s).`,
          "success"
        );
        $("ask-name").value = "";
        $("ask-phone").value = "";
        await loadHubOverview();

        // Jump straight to Search Map centered on the newly posted request!
        $("search-blood-group").value = created.blood_group;
        $("search-lat").value = created.latitude;
        $("search-lon").value = created.longitude;
        switchTab("search");
        await runNearestDonorSearch();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Ask Feed delegation (Show on map / Go to Donate)
    $("ask-requests-feed").addEventListener("click", async (e) => {
      const findBtn = e.target.closest("[data-find-for-req]");
      if (findBtn) {
        const reqId = parseInt(findBtn.getAttribute("data-find-for-req"), 10);
        const req = state.requests.find((r) => r.id === reqId);
        if (req) {
          $("search-blood-group").value = req.blood_group;
          $("search-lat").value = req.latitude;
          $("search-lon").value = req.longitude;
          switchTab("search");
          await runNearestDonorSearch();
        }
        return;
      }
      if (e.target.closest("[data-goto-donate]")) {
        switchTab("donate");
      }
    });

    // Quick Donor Registration Submit
    $("form-quick-donor").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/api/hub/donate-register", {
          method: "POST",
          auth: false,
          body: {
            name: $("qd-name").value.trim(),
            phone: $("qd-phone").value.trim(),
            blood_group: $("qd-blood-group").value,
            sex: $("qd-sex").value,
            weight_kg: parseFloat($("qd-weight").value),
            dob: $("qd-dob").value,
            last_donation_date: $("qd-last-donation").value || null,
            latitude: parseFloat($("qd-lat").value),
            longitude: parseFloat($("qd-lon").value),
          },
        });
        state.lastRegisteredDonorId = res.donor_id;
        $("qd-name").value = "";
        $("qd-phone").value = "";

        if (res.eligible_today) {
          toast(
            `${res.name} (${res.blood_group}) registered & ELIGIBLE! Select them on the left to donate now.`,
            "success"
          );
        } else {
          toast(
            `${res.name} registered, but currently ineligible: ${res.reasons.join(" ")}`,
            "info"
          );
        }
        await loadHubOverview();
        await runNearestDonorSearch();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Fulfill / Donate 1 Unit click
    $("donate-open-requests").addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-fulfill-req]");
      if (!btn) return;
      const reqId = parseInt(btn.getAttribute("data-fulfill-req"), 10);
      const selectEl = $(`donor-pick-${reqId}`);
      if (!selectEl || !selectEl.value) return;

      btn.disabled = true;
      try {
        const res = await api("/api/hub/donate-fulfill", {
          method: "POST",
          auth: false,
          body: {
            request_id: reqId,
            donor_id: parseInt(selectEl.value, 10),
          },
        });
        toast(res.message, "success");
        await loadHubOverview();
        await runNearestDonorSearch();
      } catch (err) {
        toast(err.message, "error");
        btn.disabled = false;
      }
    });

    // Directory filters
    $("dir-filter-group").addEventListener("change", renderDirectoryTables);
    $("dir-filter-elig").addEventListener("change", renderDirectoryTables);

    // JWT Login / Register / Logout
    $("form-jwt-login").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/auth/login", {
          method: "POST",
          auth: false,
          body: {
            email: $("jwt-email").value.trim(),
            password: $("jwt-password").value,
          },
        });
        state.token = res.access_token;
        localStorage.setItem(TOKEN_KEY, res.access_token);
        toast(`Authenticated as ${res.user.name} (${res.user.role})`, "success");
        await refreshJwtAccountState();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("btn-jwt-logout").addEventListener("click", async () => {
      try {
        await api("/auth/logout", { method: "POST" });
      } catch (_err) {
        // Ignore
      }
      state.token = null;
      localStorage.removeItem(TOKEN_KEY);
      toast("JWT session revoked in SQLite.", "info");
      await refreshJwtAccountState();
    });

    $("form-jwt-register").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const email = $("jreg-email").value.trim();
        const pw = $("jreg-pw").value;
        await api("/auth/register", {
          method: "POST",
          auth: false,
          body: {
            role: $("jreg-role").value,
            name: $("jreg-name").value.trim(),
            email,
            phone: $("jreg-phone").value.trim(),
            password: pw,
            confirm_password: $("jreg-confirm").value,
          },
        });
        $("jwt-email").value = email;
        $("jwt-password").value = pw;
        $("form-jwt-register").reset();
        toast("Account created! Click 'Sign In with JWT' on the left.", "success");
      } catch (err) {
        toast(err.message, "error");
      }
    });
  }

  /* -------------------- Health & Bootstrap -------------------- */
  async function checkHealth() {
    const pill = $("api-status-pill");
    const label = $("api-status-text");
    try {
      const h = await api("/health", { auth: false });
      pill.classList.remove("offline");
      label.textContent = h.status === "ok" ? "Live · SQLite Ready" : "Degraded";
    } catch (_err) {
      pill.classList.add("offline");
      label.textContent = "Offline";
    }
  }

  async function init() {
    bindEvents();
    initSearchMap();
    await checkHealth();
    await loadHubOverview();
    await runNearestDonorSearch();
    await refreshJwtAccountState();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
