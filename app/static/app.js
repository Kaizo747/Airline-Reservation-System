const state = {
  token: localStorage.getItem("skyledger_token") || null,
  user: null,
  airports: [],
  flights: [],
  selectedFlight: null,
  seatMap: [],
  heldSeat: null,
  holdExpiresAt: null,
  holdTimerInterval: null,
  idempotencyKey: null,
  authMode: "login",
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function showToast(message, type = "success") {
  const el = $("#toast");
  el.textContent = message;
  el.className = `toast ${type}`;
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => {
    el.className = "toast hidden";
  }, 4500);
}

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatUtc(isoString) {
  const d = new Date(isoString);
  return d.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "UTC",
  }) + " UTC";
}

function formatDuration(dep, arr) {
  const mins = Math.round((new Date(arr) - new Date(dep)) / 60000);
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return m ? `${h}h ${m}m` : `${h}h`;
}

function newUuid() {
  if (crypto && crypto.randomUUID) return crypto.randomUUID();
  return "idem-" + Math.random().toString(36).slice(2, 12);
}

async function apiFetch(path, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.token) {
    headers["Authorization"] = `Bearer ${state.token}`;
  }
  if (options.body && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }

  const res = await fetch(path, { ...options, headers });
  const reqId = res.headers.get("X-Request-ID") || "-";
  const procMs = res.headers.get("X-Process-Time-Ms") || "-";
  const replay = res.headers.get("X-Idempotent-Replay");
  const method = (options.method || "GET").toUpperCase();

  let telemetry = `${method} ${path} -> ${res.status} · ${procMs} ms · req_id=${reqId}`;
  if (replay === "true") telemetry += " · [IDEMPOTENT REPLAY]";
  $("#telemetryText").textContent = telemetry;

  let data = null;
  if (res.status !== 204) {
    const text = await res.text();
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = text;
    }
  }
  return { res, data, reqId, procMs, replay };
}

/* ---------------- AUTHENTICATION ---------------- */
async function loadCurrentUser() {
  if (!state.token) {
    state.user = null;
    renderAuthControls();
    return;
  }
  const { res, data } = await apiFetch("/auth/me");
  if (res.ok) {
    state.user = data;
  } else {
    state.token = null;
    state.user = null;
    localStorage.removeItem("skyledger_token");
  }
  renderAuthControls();
}

async function loginWithCredentials(email, password) {
  const { res, data } = await apiFetch("/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
  if (!res.ok) {
    showToast(data?.detail || "Login failed", "error");
    return false;
  }
  state.token = data.access_token;
  localStorage.setItem("skyledger_token", state.token);
  await loadCurrentUser();
  showToast(`Signed in as ${state.user.full_name}`);
  refreshActiveViews();
  return true;
}

function renderAuthControls() {
  const container = $("#authControls");
  if (state.user) {
    const roleLabel = state.user.is_admin ? "Admin" : "Customer";
    const roleClass = state.user.is_admin ? "role-chip admin" : "role-chip";
    container.innerHTML = `
      <div class="user-pill">
        <span>${escapeHtml(state.user.full_name)}</span>
        <span class="${roleClass}">${roleLabel}</span>
      </div>
      <button class="btn btn-sm btn-dark-ghost" id="logoutBtn">Sign Out</button>
    `;
    $("#logoutBtn").addEventListener("click", () => {
      state.token = null;
      state.user = null;
      localStorage.removeItem("skyledger_token");
      clearHoldState();
      renderAuthControls();
      refreshActiveViews();
      showToast("Signed out");
    });
  } else {
    container.innerHTML = `
      <button class="btn btn-sm btn-dark-ghost" id="demoCustomerBtn">Demo Customer</button>
      <button class="btn btn-sm btn-dark-ghost" id="demoAdminBtn">Demo Admin</button>
      <button class="btn btn-sm btn-primary" id="openAuthBtn">Sign In</button>
    `;
    $("#demoCustomerBtn").addEventListener("click", () =>
      loginWithCredentials("demo@skyledger.dev", "DemoPass123!")
    );
    $("#demoAdminBtn").addEventListener("click", () =>
      loginWithCredentials("ops@skyledger.dev", "AdminPass123!")
    );
    $("#openAuthBtn").addEventListener("click", () => openAuthModal("login"));
  }
  updateAdminVisibility();
}

function openAuthModal(mode = "login") {
  state.authMode = mode;
  $$(".mode-btn").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
  $("#fullNameField").classList.toggle("hidden", mode === "login");
  $("#authModalTitle").textContent = mode === "login" ? "Sign In to SkyLedger" : "Create Passenger Account";
  $("#authSubmitBtn").textContent = mode === "login" ? "Sign In" : "Create Account";
  $("#authModal").classList.remove("hidden");
}

function closeAuthModal() {
  $("#authModal").classList.add("hidden");
}

/* ---------------- AIRPORTS & FLIGHTS ---------------- */
async function loadAirports() {
  const { res, data } = await apiFetch("/airports");
  if (!res.ok) return;
  state.airports = data;
  const optionsHtml = data
    .map((a) => `<option value="${escapeHtml(a.code)}">${escapeHtml(a.code)} — ${escapeHtml(a.city)}</option>`)
    .join("");
  $("#originSelect").innerHTML = `<option value="">Any Origin</option>${optionsHtml}`;
  $("#destSelect").innerHTML = `<option value="">Any Destination</option>${optionsHtml}`;
  $("#adminOriginSelect").innerHTML = optionsHtml;
  $("#adminDestSelect").innerHTML = optionsHtml;
  if (data.length > 1) $("#adminDestSelect").selectedIndex = 1;
}

async function searchFlights(filters = {}) {
  const params = new URLSearchParams();
  if (filters.origin) params.set("origin", filters.origin);
  if (filters.destination) params.set("destination", filters.destination);
  if (filters.travel_date) params.set("travel_date", filters.travel_date);
  const query = params.toString() ? `?${params.toString()}` : "";
  const { res, data } = await apiFetch(`/flights${query}`);
  if (!res.ok) {
    showToast(data?.detail || "Could not load flights", "error");
    return;
  }
  state.flights = data;
  renderFlightsList();
  renderLabFlightSelect();

  if (state.selectedFlight) {
    const updated = data.find((f) => f.id === state.selectedFlight.id);
    if (updated) {
      state.selectedFlight = updated;
      await loadSeatMap(updated.id);
    }
  }
}

function renderFlightsList() {
  const list = $("#flightsList");
  $("#flightCountTag").textContent = `${state.flights.length} route${state.flights.length === 1 ? "" : "s"}`;
  $("#flightsSubtitle").textContent = state.flights.length
    ? "Click a flight to inspect its live cabin seat map."
    : "No scheduled flights match your filters.";

  if (!state.flights.length) {
    list.innerHTML = `<div class="empty-state"><p>No matching flights found. Try clicking <strong>Show All</strong>.</p></div>`;
    return;
  }

  list.innerHTML = state.flights
    .map((f) => {
      const isSelected = state.selectedFlight && state.selectedFlight.id === f.id;
      const badgeClass = f.available_seats > 4 ? "badge-green" : f.available_seats > 0 ? "badge-amber" : "badge-red";
      return `
        <div class="flight-card ${isSelected ? "selected" : ""}" data-flight-id="${f.id}">
          <div class="flight-top">
            <span class="flight-num mono">${escapeHtml(f.flight_number)}</span>
            <span class="flight-price mono">$${Number(f.price).toFixed(2)}</span>
          </div>
          <div class="flight-route">
            <span class="airport-code">${escapeHtml(f.origin_code)}</span>
            <div class="route-line"><span>✈ ${formatDuration(f.departure_at, f.arrival_at)}</span></div>
            <span class="airport-code">${escapeHtml(f.destination_code)}</span>
          </div>
          <div class="flight-meta">
            <span>${formatUtc(f.departure_at)}</span>
            <span class="badge ${badgeClass}">${f.available_seats} / ${f.seat_capacity} seats left</span>
          </div>
        </div>
      `;
    })
    .join("");

  $$(".flight-card").forEach((card) => {
    card.addEventListener("click", async () => {
      const id = Number(card.dataset.flightId);
      const flight = state.flights.find((f) => f.id === id);
      if (!flight) return;
      if (state.selectedFlight?.id !== id) {
        clearHoldState();
      }
      state.selectedFlight = flight;
      renderFlightsList();
      await loadSeatMap(id);
    });
  });
}

/* ---------------- SEAT MAP & HOLDS ---------------- */
function clearHoldState() {
  state.heldSeat = null;
  state.holdExpiresAt = null;
  state.idempotencyKey = null;
  clearInterval(state.holdTimerInterval);
  $("#holdTimerBadge").classList.add("hidden");
  $("#checkoutBar").classList.add("hidden");
}

function startHoldTimer() {
  clearInterval(state.holdTimerInterval);
  const badge = $("#holdTimerBadge");
  const update = () => {
    if (!state.holdExpiresAt) return;
    const secs = Math.max(0, Math.floor((new Date(state.holdExpiresAt) - Date.now()) / 1000));
    const mm = String(Math.floor(secs / 60)).padStart(2, "0");
    const ss = String(secs % 60).padStart(2, "0");
    badge.textContent = `Hold: ${mm}:${ss}`;
    badge.classList.remove("hidden");
    if (secs === 0) {
      clearHoldState();
      if (state.selectedFlight) loadSeatMap(state.selectedFlight.id);
      showToast("Seat hold expired", "error");
    }
  };
  update();
  state.holdTimerInterval = setInterval(update, 1000);
}

async function loadSeatMap(flightId) {
  const { res, data } = await apiFetch(`/flights/${flightId}/seat-map`);
  if (!res.ok) return;
  state.seatMap = data;
  const f = state.selectedFlight;
  $("#seatPanelTitle").textContent = `${f.flight_number} · ${f.origin_code} → ${f.destination_code}`;
  $("#seatPanelSubtitle").textContent = `${formatUtc(f.departure_at)} · $${Number(f.price).toFixed(2)} per seat`;

  // Sync hold state if user already holds a seat on this flight
  const myHold = data.find((s) => s.status === "held" && s.held_by_me);
  if (myHold) {
    state.heldSeat = myHold;
    state.holdExpiresAt = myHold.hold_expires_at;
    if (!state.idempotencyKey) state.idempotencyKey = newUuid();
    startHoldTimer();
    showCheckoutBar(myHold);
  } else {
    clearHoldState();
  }

  renderSeatMap();
}

function showCheckoutBar(seatItem) {
  const f = state.selectedFlight;
  $("#selectedSeatText").textContent = `${seatItem.seat_label} (#${seatItem.seat_number})`;
  $("#selectedFareText").textContent = `$${Number(f.price).toFixed(2)}`;
  $("#idempotencyPreview").textContent = state.idempotencyKey;
  $("#checkoutBar").classList.remove("hidden");
}

function renderSeatMap() {
  const container = $("#seatMapContainer");
  container.className = "";
  const rows = new Map();
  for (const s of state.seatMap) {
    if (!rows.has(s.row)) rows.set(s.row, []);
    rows.get(s.row).push(s);
  }

  let rowsHtml = "";
  for (const [rowNum, seats] of rows.entries()) {
    const byCol = Object.fromEntries(seats.map((s) => [s.column, s]));
    const cell = (col) => {
      const s = byCol[col];
      if (!s) return `<div></div>`;
      let cls = "available";
      let disabled = "";
      let title = `Seat ${s.seat_label} — Available`;
      if (s.status === "booked") {
        cls = "booked";
        disabled = "disabled";
        title = `Seat ${s.seat_label} — Booked`;
      } else if (s.status === "held") {
        if (s.held_by_me) {
          cls = "held-mine";
          title = `Seat ${s.seat_label} — Held by you`;
        } else {
          cls = "held-other";
          disabled = "disabled";
          title = `Seat ${s.seat_label} — Held by another passenger`;
        }
      }
      return `<button type="button" class="seat-btn ${cls}" data-seat="${s.seat_number}" title="${title}" ${disabled}>${s.seat_label}</button>`;
    };

    rowsHtml += `
      <div class="cabin-row">
        ${cell("A")}
        ${cell("B")}
        <div class="aisle-num">${rowNum}</div>
        ${cell("C")}
        ${cell("D")}
      </div>
    `;
  }

  container.innerHTML = `
    <div class="seat-legend">
      <span class="legend-item"><span class="legend-dot" style="background:#10b981;"></span>Available</span>
      <span class="legend-item"><span class="legend-dot" style="background:#2563eb;"></span>Your Hold</span>
      <span class="legend-item"><span class="legend-dot" style="background:#f59e0b;"></span>Held (Other)</span>
      <span class="legend-item"><span class="legend-dot" style="background:#cbd5e1;"></span>Booked</span>
    </div>
    <div class="fuselage">
      <div class="cockpit-nose">Front Cabin</div>
      <div class="cabin-headers">
        <span>A</span><span>B</span><span></span><span>C</span><span>D</span>
      </div>
      ${rowsHtml}
    </div>
  `;

  $$(".seat-btn.available").forEach((btn) => {
    btn.addEventListener("click", () => acquireSeatHold(Number(btn.dataset.seat)));
  });
}

async function acquireSeatHold(seatNumber) {
  if (!state.user) {
    showToast("Sign in first (or click Demo Customer) to hold a seat", "error");
    openAuthModal("login");
    return;
  }
  const f = state.selectedFlight;
  // Release previous hold if switching seats
  if (state.heldSeat && state.heldSeat.seat_number !== seatNumber) {
    await apiFetch(`/flights/${f.id}/holds/${state.heldSeat.seat_number}`, { method: "DELETE" });
  }
  const { res, data } = await apiFetch(`/flights/${f.id}/holds`, {
    method: "POST",
    body: JSON.stringify({ seat_number: seatNumber, ttl_seconds: 300 }),
  });
  if (!res.ok) {
    showToast(data?.detail || "Unable to hold seat", "error");
    await loadSeatMap(f.id);
    return;
  }
  state.idempotencyKey = newUuid();
  showToast(`Seat ${data.seat_label} locked for 5 minutes`);
  await searchFlights(currentFilters());
}

async function releaseCurrentHold() {
  if (!state.selectedFlight || !state.heldSeat) return;
  const { res } = await apiFetch(
    `/flights/${state.selectedFlight.id}/holds/${state.heldSeat.seat_number}`,
    { method: "DELETE" }
  );
  if (res.ok) {
    clearHoldState();
    showToast("Seat hold released");
    await searchFlights(currentFilters());
  }
}

async function confirmBooking() {
  if (!state.selectedFlight || !state.heldSeat) return;
  const btn = $("#confirmBookingBtn");
  btn.disabled = true;
  const { res, data } = await apiFetch("/bookings", {
    method: "POST",
    headers: { "Idempotency-Key": state.idempotencyKey || newUuid() },
    body: JSON.stringify({
      flight_id: state.selectedFlight.id,
      seat_number: state.heldSeat.seat_number,
    }),
  });
  btn.disabled = false;

  if (!res.ok) {
    showToast(data?.detail || "Booking failed", "error");
    await searchFlights(currentFilters());
    return;
  }
  clearHoldState();
  showToast(`Confirmed! PNR ${data.booking_reference} issued for seat ${data.seat_label}`);
  openBoardingPass(data);
  await searchFlights(currentFilters());
}

/* ---------------- TRIPS & BOARDING PASS ---------------- */
async function loadMyTrips() {
  const container = $("#tripsContainer");
  if (!state.user) {
    container.innerHTML = `<div class="empty-state"><p>Sign in to view your confirmed and past reservations.</p></div>`;
    return;
  }
  const { res, data } = await apiFetch("/bookings/me");
  if (!res.ok) {
    container.innerHTML = `<div class="empty-state"><p>Could not load bookings.</p></div>`;
    return;
  }
  renderTrips(data);
}

function renderTrips(bookings) {
  const container = $("#tripsContainer");
  if (!bookings.length) {
    container.innerHTML = `<div class="empty-state"><p>No bookings yet. Head to <strong>Book Flights</strong> to reserve your first seat!</p></div>`;
    return;
  }
  container.innerHTML = `<div class="trips-grid">` + bookings.map((b) => {
    const statusBadge = b.status === "confirmed"
      ? `<span class="badge badge-green">confirmed</span>`
      : `<span class="badge badge-slate">cancelled</span>`;
    return `
      <div class="trip-card">
        <div class="trip-head">
          <span class="pnr-box">${escapeHtml(b.booking_reference)}</span>
          ${statusBadge}
        </div>
        <div>
          <strong>${escapeHtml(b.flight_number)} · ${escapeHtml(b.origin_code)} → ${escapeHtml(b.destination_code)}</strong>
          <div class="muted small">${formatUtc(b.departure_at)}</div>
        </div>
        <div class="flight-meta">
          <span>Seat <strong class="mono">${escapeHtml(b.seat_label)}</strong> (#${b.seat_number})</span>
          <span class="mono">$${Number(b.price_paid).toFixed(2)}</span>
        </div>
        <div class="trip-actions">
          <button class="btn btn-sm btn-ghost view-pass-btn" data-booking='${escapeHtml(JSON.stringify(b))}'>Boarding Pass</button>
          ${b.status === "confirmed" ? `<button class="btn btn-sm btn-danger cancel-booking-btn" data-id="${b.id}">Cancel</button>` : ""}
        </div>
      </div>
    `;
  }).join("") + `</div>`;

  $$(".view-pass-btn").forEach((btn) => {
    btn.addEventListener("click", () => openBoardingPass(JSON.parse(btn.dataset.booking)));
  });

  $$(".cancel-booking-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const { res, data } = await apiFetch(`/bookings/${btn.dataset.id}/cancel`, { method: "POST" });
      if (!res.ok) {
        showToast(data?.detail || "Unable to cancel booking", "error");
        return;
      }
      showToast(`Booking ${data.booking_reference} cancelled — seat ${data.seat_label} released`);
      await loadMyTrips();
      await searchFlights(currentFilters());
    });
  });
}

function openBoardingPass(b) {
  const passengerName = state.user?.full_name || "Passenger";
  const bars = Array.from({ length: 28 }, (_, i) => {
    const w = ((b.booking_reference.charCodeAt(i % b.booking_reference.length) + i) % 3) + 1;
    const x = i * 4.2;
    return `<rect x="${x}" y="0" width="${w}" height="32" fill="#0f172a" />`;
  }).join("");

  $("#boardingPassContent").innerHTML = `
    <div class="pass-ticket">
      <div class="pass-top">
        <div>
          <div class="small" style="opacity:0.8">SKYLEDGER AIRWAYS</div>
          <div style="font-size:1.35rem;font-weight:700">${escapeHtml(b.origin_code)} ✈ ${escapeHtml(b.destination_code)}</div>
        </div>
        <div style="text-align:right">
          <div class="small" style="opacity:0.8">PNR</div>
          <div class="mono" style="font-size:1.3rem;font-weight:700;letter-spacing:0.1em">${escapeHtml(b.booking_reference)}</div>
        </div>
      </div>
      <div class="pass-body">
        <div>
          <div class="pass-field-label">Passenger</div>
          <div class="pass-field-val">${escapeHtml(passengerName)}</div>
        </div>
        <div>
          <div class="pass-field-label">Flight</div>
          <div class="pass-field-val mono">${escapeHtml(b.flight_number)}</div>
        </div>
        <div>
          <div class="pass-field-label">Seat</div>
          <div class="pass-field-val mono">${escapeHtml(b.seat_label)}</div>
        </div>
        <div>
          <div class="pass-field-label">Departure</div>
          <div class="pass-field-val small">${formatUtc(b.departure_at)}</div>
        </div>
        <div>
          <div class="pass-field-label">Fare Paid</div>
          <div class="pass-field-val mono">$${Number(b.price_paid).toFixed(2)}</div>
        </div>
        <div>
          <div class="pass-field-label">Status</div>
          <div class="pass-field-val">${escapeHtml(b.status.toUpperCase())}</div>
        </div>
      </div>
      <div class="pass-barcode">
        <svg width="120" height="32" viewBox="0 0 120 32">${bars}</svg>
        <span class="mono small muted">ID #${b.id} · ${escapeHtml(b.booking_reference)}</span>
      </div>
    </div>
  `;
  $("#passModal").classList.remove("hidden");
}

/* ---------------- CONCURRENCY LAB ---------------- */
function renderLabFlightSelect() {
  const sel = $("#labFlightSelect");
  if (!state.flights.length) {
    sel.innerHTML = `<option value="">No scheduled flights</option>`;
    return;
  }
  sel.innerHTML = state.flights
    .map((f) => `<option value="${f.id}">${escapeHtml(f.flight_number)} (${escapeHtml(f.origin_code)}→${escapeHtml(f.destination_code)}, ${f.available_seats} free)</option>`)
    .join("");
}

async function runConcurrencyRace() {
  if (!state.user) {
    showToast("Sign in first to run the concurrency test", "error");
    openAuthModal("login");
    return;
  }
  const flightId = Number($("#labFlightSelect").value);
  const seatNumber = Number($("#labSeatInput").value);
  if (!flightId || !seatNumber) return;

  const btn = $("#runRaceBtn");
  btn.disabled = true;
  $("#raceResults").innerHTML = "Firing 5 parallel POST /bookings requests…";

  const promises = Array.from({ length: 5 }, (_, idx) =>
    apiFetch("/bookings", {
      method: "POST",
      body: JSON.stringify({ flight_id: flightId, seat_number: seatNumber }),
    }).then((r) => ({ idx: idx + 1, ...r }))
  );

  const results = await Promise.all(promises);
  btn.disabled = false;

  const won = results.filter((r) => r.res.status === 201).length;
  const conflicts = results.filter((r) => r.res.status === 409).length;

  $("#raceResults").innerHTML =
    `<div style="margin-bottom:0.5rem;color:#93c5fd;">Summary: ${won} × 201 Created · ${conflicts} × 409 Conflict</div>` +
    results
      .map((r) => {
        const cls = r.res.status === 201 ? "status-201" : r.res.status === 409 ? "status-409" : "status-err";
        const detail = r.res.status === 201
          ? `PNR=${r.data.booking_reference} seat=${r.data.seat_label}`
          : r.data?.detail || "error";
        return `<div class="lab-row"><span class="${cls}">Worker #${r.idx} → HTTP ${r.res.status}</span><span>${escapeHtml(detail)} (${r.procMs} ms, req=${r.reqId})</span></div>`;
      })
      .join("");

  await searchFlights(currentFilters());
}

async function runIdempotencyTest() {
  if (!state.user) {
    showToast("Sign in first to test idempotent retries", "error");
    openAuthModal("login");
    return;
  }
  const flightId = Number($("#labFlightSelect").value);
  const seatNumber = Number($("#idemSeatInput").value);
  if (!flightId || !seatNumber) return;

  const sharedKey = "lab-" + newUuid();
  const payload = JSON.stringify({ flight_id: flightId, seat_number: seatNumber });

  const first = await apiFetch("/bookings", {
    method: "POST",
    headers: { "Idempotency-Key": sharedKey },
    body: payload,
  });
  const second = await apiFetch("/bookings", {
    method: "POST",
    headers: { "Idempotency-Key": sharedKey },
    body: payload,
  });

  const rows = [
    { label: "Attempt #1 (Original)", r: first },
    { label: "Attempt #2 (Network Retry)", r: second },
  ];

  $("#idemResults").innerHTML =
    `<div style="margin-bottom:0.5rem;color:#93c5fd;">Shared Idempotency-Key: ${escapeHtml(sharedKey)}</div>` +
    rows
      .map(({ label, r }) => {
        const cls = r.res.status === 201 ? "status-201" : "status-err";
        const replayTag = r.replay === "true" ? " [X-Idempotent-Replay: true]" : "";
        const info = r.res.ok ? `PNR=${r.data.booking_reference}${replayTag}` : r.data?.detail || "error";
        return `<div class="lab-row"><span class="${cls}">${label} → HTTP ${r.res.status}</span><span>${escapeHtml(info)}</span></div>`;
      })
      .join("");

  await searchFlights(currentFilters());
}

/* ---------------- ADMIN OPS ---------------- */
function updateAdminVisibility() {
  const isAdmin = Boolean(state.user && state.user.is_admin);
  $("#adminGate").classList.toggle("hidden", isAdmin);
  $("#adminWorkspace").classList.toggle("hidden", !isAdmin);
}

async function loadAdminDashboard() {
  updateAdminVisibility();
  if (!state.user?.is_admin) return;

  const { res, data } = await apiFetch("/admin/analytics");
  if (!res.ok) return;

  $("#adminKpis").innerHTML = `
    <div class="kpi-card"><div class="kpi-label">Total Revenue</div><div class="kpi-value mono">$${Number(data.total_revenue).toFixed(2)}</div></div>
    <div class="kpi-card"><div class="kpi-label">Confirmed Bookings</div><div class="kpi-value mono">${data.total_confirmed_bookings}</div></div>
    <div class="kpi-card"><div class="kpi-label">Avg Load Factor</div><div class="kpi-value mono">${data.average_occupancy_rate}%</div></div>
    <div class="kpi-card"><div class="kpi-label">Active Seat Holds</div><div class="kpi-value mono">${data.active_seat_holds}</div></div>
  `;

  $("#adminFlightsTable").innerHTML = `
    <table class="data-table">
      <thead>
        <tr>
          <th>Flight</th>
          <th>Route</th>
          <th>Load Factor</th>
          <th>Revenue</th>
          <th>Status</th>
          <th>Actions</th>
        </tr>
      </thead>
      <tbody>
        ${data.flights
          .map(
            (f) => `
          <tr>
            <td class="mono"><strong>${escapeHtml(f.flight_number)}</strong></td>
            <td>${escapeHtml(f.route)}</td>
            <td>
              <div class="progress-track"><div class="progress-fill" style="width:${f.occupancy_rate}%"></div></div>
              <span class="mono small">${f.confirmed_bookings}/${f.seat_capacity}</span>
            </td>
            <td class="mono">$${Number(f.revenue).toFixed(2)}</td>
            <td><span class="badge ${f.status === "scheduled" ? "badge-green" : "badge-red"}">${escapeHtml(f.status)}</span></td>
            <td>
              <div style="display:flex;gap:0.35rem;">
                <button class="btn btn-sm btn-ghost manifest-btn" data-id="${f.flight_id}" data-num="${escapeHtml(f.flight_number)}">Manifest</button>
                ${f.status === "scheduled" ? `<button class="btn btn-sm btn-danger cancel-flight-btn" data-id="${f.flight_id}">Cancel</button>` : ""}
              </div>
            </td>
          </tr>
        `
          )
          .join("")}
      </tbody>
    </table>
  `;

  $$(".manifest-btn").forEach((btn) => {
    btn.addEventListener("click", () => loadManifest(Number(btn.dataset.id), btn.dataset.num));
  });

  $$(".cancel-flight-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const { res: cRes, data: cData } = await apiFetch(`/admin/flights/${btn.dataset.id}/cancel`, {
        method: "POST",
      });
      if (!cRes.ok) {
        showToast(cData?.detail || "Could not cancel flight", "error");
        return;
      }
      showToast(`Flight ${cData.flight_number} cancelled`);
      await loadAdminDashboard();
      await searchFlights(currentFilters());
    });
  });
}

async function loadManifest(flightId, flightNum) {
  const { res, data } = await apiFetch(`/admin/flights/${flightId}/bookings`);
  if (!res.ok) return;
  $("#manifestTitle").textContent = `Passenger Manifest — ${flightNum}`;
  $("#manifestBody").innerHTML = data.length
    ? `<table class="data-table">
        <thead><tr><th>PNR</th><th>Seat</th><th>Passenger</th><th>Email</th><th>Fare</th><th>Status</th></tr></thead>
        <tbody>
          ${data
            .map(
              (p) => `<tr>
                <td class="mono"><strong>${escapeHtml(p.booking_reference)}</strong></td>
                <td class="mono">${escapeHtml(p.seat_label)}</td>
                <td>${escapeHtml(p.full_name)}</td>
                <td>${escapeHtml(p.email)}</td>
                <td class="mono">$${Number(p.price_paid).toFixed(2)}</td>
                <td><span class="badge ${p.status === "confirmed" ? "badge-green" : "badge-slate"}">${escapeHtml(p.status)}</span></td>
              </tr>`
            )
            .join("")}
        </tbody>
      </table>`
    : `<p class="muted">No bookings recorded for this flight yet.</p>`;
  $("#manifestCard").classList.remove("hidden");
}

/* ---------------- HELPERS & EVENTS ---------------- */
function currentFilters() {
  return {
    origin: $("#originSelect").value,
    destination: $("#destSelect").value,
    travel_date: $("#travelDate").value,
  };
}

function refreshActiveViews() {
  searchFlights(currentFilters());
  loadMyTrips();
  loadAdminDashboard();
}

function setDefaultAdminTimes() {
  const form = $("#createFlightForm");
  const dep = new Date(Date.now() + 48 * 3600 * 1000);
  const arr = new Date(dep.getTime() + 4 * 3600 * 1000);
  const toLocalInput = (d) => d.toISOString().slice(0, 16);
  form.elements.departure_at.value = toLocalInput(dep);
  form.elements.arrival_at.value = toLocalInput(arr);
}

function init() {
  // Navigation tabs
  $$(".nav-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      $$(".nav-tab").forEach((t) => t.classList.remove("active"));
      $$(".tab-panel").forEach((p) => p.classList.remove("active"));
      tab.classList.add("active");
      $(`#tab-${tab.dataset.tab}`).classList.add("active");
      if (tab.dataset.tab === "trips") loadMyTrips();
      if (tab.dataset.tab === "admin") loadAdminDashboard();
    });
  });

  // Search
  $("#searchForm").addEventListener("submit", (e) => {
    e.preventDefault();
    searchFlights(currentFilters());
  });

  $("#resetSearchBtn").addEventListener("click", () => {
    $("#originSelect").value = "";
    $("#destSelect").value = "";
    $("#travelDate").value = "";
    searchFlights({});
  });

  // Checkout actions
  $("#releaseHoldBtn").addEventListener("click", releaseCurrentHold);
  $("#confirmBookingBtn").addEventListener("click", confirmBooking);

  // Trips & PNR
  $("#refreshTripsBtn").addEventListener("click", loadMyTrips);
  $("#pnrLookupForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const pnr = $("#pnrInput").value.trim().toUpperCase();
    if (!pnr) {
      loadMyTrips();
      return;
    }
    if (!state.user) {
      showToast("Sign in first to look up a PNR", "error");
      openAuthModal("login");
      return;
    }
    const { res, data } = await apiFetch(`/bookings/ref/${encodeURIComponent(pnr)}`);
    if (!res.ok) {
      showToast(data?.detail || "PNR not found", "error");
      return;
    }
    renderTrips([data]);
  });

  // Concurrency Lab
  $("#runRaceBtn").addEventListener("click", runConcurrencyRace);
  $("#runIdemBtn").addEventListener("click", runIdempotencyTest);

  // Admin
  $("#quickAdminBtn").addEventListener("click", () =>
    loginWithCredentials("ops@skyledger.dev", "AdminPass123!")
  );
  $("#refreshAdminBtn").addEventListener("click", loadAdminDashboard);
  $("#closeManifestBtn").addEventListener("click", () => $("#manifestCard").classList.add("hidden"));

  $("#createFlightForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    const payload = {
      flight_number: f.elements.flight_number.value.trim().toUpperCase(),
      origin_code: f.elements.origin_code.value,
      destination_code: f.elements.destination_code.value,
      departure_at: f.elements.departure_at.value + ":00Z",
      arrival_at: f.elements.arrival_at.value + ":00Z",
      price: f.elements.price.value,
      seat_capacity: Number(f.elements.seat_capacity.value),
    };
    const { res, data } = await apiFetch("/admin/flights", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    if (!res.ok) {
      showToast(data?.detail?.[0]?.msg || data?.detail || "Failed to create flight", "error");
      return;
    }
    showToast(`Flight ${data.flight_number} scheduled (${data.seat_capacity} seats)`);
    f.elements.flight_number.value = "";
    await loadAdminDashboard();
    await searchFlights(currentFilters());
  });

  // Auth modal
  $$(".mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => openAuthModal(btn.dataset.mode));
  });
  $("#closeAuthModal").addEventListener("click", closeAuthModal);
  $("#authModalBackdrop").addEventListener("click", closeAuthModal);
  $("#closePassModal").addEventListener("click", () => $("#passModal").classList.add("hidden"));
  $("#passModalBackdrop").addEventListener("click", () => $("#passModal").classList.add("hidden"));

  $("#authForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const email = $("#authEmail").value.trim();
    const password = $("#authPassword").value;
    if (state.authMode === "register") {
      const fullName = $("#authFullName").value.trim();
      const { res, data } = await apiFetch("/auth/register", {
        method: "POST",
        body: JSON.stringify({ email, full_name: fullName, password }),
      });
      if (!res.ok) {
        showToast(data?.detail || "Registration failed", "error");
        return;
      }
      showToast("Account created — signing you in…");
    }
    const ok = await loginWithCredentials(email, password);
    if (ok) closeAuthModal();
  });

  setDefaultAdminTimes();
  loadAirports();
  loadCurrentUser().then(() => {
    searchFlights({});
    loadMyTrips();
  });
}

init();
