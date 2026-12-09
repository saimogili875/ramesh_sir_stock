(() => {
  const REFRESH_STORAGE_KEY = "nifty_refresh_interval";

  const expirySelect = document.getElementById("expiry-select");
  const spotInput = document.getElementById("spot-input");
  const targetInput = document.getElementById("target-input");
  const targetHint = document.getElementById("target-hint");
  const beMinInput = document.getElementById("be-min-input");
  const roiMinInput = document.getElementById("roi-min-input");
  const lotInput = document.getElementById("lot-input");
  const refreshSelect = document.getElementById("refresh-select");
  const applyBtn = document.getElementById("apply-btn");
  const toggleEntryBtn = document.getElementById("toggle-entry-btn");
  const entryPanel = document.getElementById("entry-panel");
  const tbody = document.getElementById("options-tbody");
  const alertBanner = document.getElementById("alert-banner");
  const marketBadge = document.getElementById("market-badge");
  const metaSpot = document.getElementById("meta-spot");
  const metaAtm = document.getElementById("meta-atm");
  const metaUpdated = document.getElementById("meta-updated");
  const staleBadge = document.getElementById("stale-badge");
  const metaFeed = document.getElementById("meta-feed");
  const metaUpstox = document.getElementById("meta-upstox");
  const metaClosedNote = document.getElementById("meta-closed-note");
  const metaSellScenario = document.getElementById("meta-sell-scenario");
  const sellScenarioSelect = document.getElementById("sell-scenario-select");
  const thRoi = document.getElementById("th-roi");
  const thMargin = document.getElementById("th-margin");
  const syncUpstoxBtn = document.getElementById("sync-upstox-btn");
  const upstoxLoginBtn = document.getElementById("upstox-login-btn");
  const classSummary = document.getElementById("classification-summary");

  const typeButtons = document.querySelectorAll("#type-toggle .toggle-btn");
  const sideButtons = document.querySelectorAll("#side-toggle .toggle-btn");
  const classChips = document.querySelectorAll("#class-chips .chip");

  const manualForm = document.getElementById("manual-form");
  const csvForm = document.getElementById("csv-form");
  const csvFileInput = document.getElementById("csv-file-input");
  const csvTextarea = document.getElementById("csv-textarea");
  const loadSampleBtn = document.getElementById("load-sample-btn");
  const clearDataBtn = document.getElementById("clear-data-btn");

  let selectedType = "ALL";
  let selectedSide = "BUY";
  let selectedClass = "ALL";
  let ws = null;
  let wsReconnectTimer = null;
  let lastExpiriesKey = "";

  const savedRefresh = localStorage.getItem(REFRESH_STORAGE_KEY);
  if (savedRefresh && ["1", "2", "5", "10"].includes(savedRefresh)) {
    refreshSelect.value = savedRefresh;
  } else {
    refreshSelect.value = "1";
  }

  function getRefreshInterval() {
    const val = Number(refreshSelect.value || "1");
    return Number.isFinite(val) && val >= 1 ? val : 1;
  }

  function showAlert(message, kind = "error") {
    alertBanner.textContent = message;
    alertBanner.className = `alert ${kind === "info" ? "alert-info" : "alert-error"}`;
  }

  function clearAlert() {
    alertBanner.textContent = "";
    alertBanner.className = "alert hidden";
  }

  function updateTargetHint() {
    const hasTarget = Boolean(targetInput.value && targetInput.value.trim() !== "");
    targetHint.classList.toggle("hidden", hasTarget);
  }

  function fmtNum(val, decimals = 2) {
    if (val === null || val === undefined || Number.isNaN(val)) return "—";
    return Number(val).toLocaleString("en-IN", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
  }

  function fmtInt(val) {
    if (val === null || val === undefined || Number.isNaN(val)) return "—";
    return Number(val).toLocaleString("en-IN");
  }

  function fmtIST(isoString) {
    if (!isoString) return "—";
    const dt = new Date(isoString);
    if (Number.isNaN(dt.getTime())) return "—";
    return (
      new Intl.DateTimeFormat("en-IN", {
        timeZone: "Asia/Kolkata",
        day: "2-digit",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: true,
      }).format(dt) + " IST"
    );
  }

  function buildQuery(includeInterval = false) {
    const params = new URLSearchParams();
    if (expirySelect.value) params.set("expiry", expirySelect.value);
    if (spotInput.value) params.set("nifty_spot", spotInput.value);
    if (targetInput.value) params.set("target_nifty", targetInput.value);
    if (lotInput.value) params.set("lot_size", lotInput.value);
    if (beMinInput.value !== "") params.set("be_min", beMinInput.value);
    if (roiMinInput.value !== "") params.set("roi_min", roiMinInput.value);
    params.set("side", selectedSide);
    if (sellScenarioSelect) params.set("sell_scenario", sellScenarioSelect.value || "flat");
    if (selectedClass !== "ALL") params.set("classification", selectedClass);
    if (includeInterval) params.set("interval", String(getRefreshInterval()));
    return params.toString();
  }

  function renderExpiries(expiries, selected) {
    const key = `${(expiries || []).join(",")}|${selected || ""}`;
    if (key === lastExpiriesKey) return;
    lastExpiriesKey = key;

    expirySelect.innerHTML = "";
    if (!expiries || expiries.length === 0) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No expiries yet";
      expirySelect.appendChild(opt);
      return;
    }
    for (const exp of expiries) {
      const opt = document.createElement("option");
      opt.value = exp;
      opt.textContent = exp;
      if (exp === selected) opt.selected = true;
      expirySelect.appendChild(opt);
    }
  }

  function classificationMeta(cls) {
    switch (cls) {
      case "QUALIFIED":
        return { rowClass: "cls-qualified", badgeClass: "badge-qualified" };
      case "PARTIAL":
        return { rowClass: "cls-partial", badgeClass: "badge-partial" };
      case "REJECTED":
        return { rowClass: "cls-rejected", badgeClass: "badge-rejected" };
      default:
        return { rowClass: "cls-nodata", badgeClass: "badge-nodata" };
    }
  }

  function buildRowCells(row) {
    const zoneClass =
      row.moneyness === "ITM"
        ? "badge-itm"
        : row.moneyness === "ATM"
        ? "badge-atm"
        : "badge-otm";

    const roiClass =
      row.roi_pct === null || row.roi_pct === undefined
        ? ""
        : row.roi_pct >= 0
        ? "pos"
        : "neg";

    const { badgeClass } = classificationMeta(row.classification);

    let marginDisplay = "—";
    if (row.margin !== null && row.margin !== undefined) {
      marginDisplay = "₹" + fmtNum(row.margin, 2);
    } else if (selectedSide === "SELL") {
      marginDisplay =
        row.no_data_reason === "margin pending"
          ? "Fetching margin..."
          : `Needs Upstox margin (${row.no_data_reason || "unavailable"})`;
    }
    const marginSource = row.margin_source || "unavailable";

    return [
      {
        html: `<strong>${fmtInt(row.strike)}</strong>${row.moneyness ? ` <span class="badge ${zoneClass}">${row.moneyness}</span>` : ""}`,
        cls: "",
      },
      { html: row.option_type, cls: "" },
      { html: fmtNum(row.ltp, 2), cls: "num" },
      { html: fmtNum(row.break_even, 2), cls: "num" },
      {
        html: row.be_pct !== null && row.be_pct !== undefined ? fmtNum(row.be_pct, 2) + "%" : "—",
        cls: "num",
      },
      {
        html: row.roi_pct !== null && row.roi_pct !== undefined ? fmtNum(row.roi_pct, 1) + "%" : "—",
        cls: `num ${roiClass}`.trim(),
      },
      {
        html: marginDisplay,
        cls: "num",
        title: `Margin source: ${marginSource}`,
      },
      {
        html: `<span class="badge ${badgeClass}">${row.classification}</span>${row.no_data_reason ? `<div class="muted small-text">${row.no_data_reason}</div>` : ""}`,
        cls: "",
      },
    ];
  }

  function updateRowElement(tr, row) {
    const { rowClass } = classificationMeta(row.classification);
    const nextRowClass = row.is_atm ? `${rowClass} row-atm` : rowClass;
    if (tr.className !== nextRowClass) {
      tr.className = nextRowClass;
    }

    const cells = buildRowCells(row);
    while (tr.children.length < cells.length) {
      tr.appendChild(document.createElement("td"));
    }
    cells.forEach((cell, idx) => {
      const td = tr.children[idx];
      if (td.className !== cell.cls) td.className = cell.cls;
      if (td.innerHTML !== cell.html) td.innerHTML = cell.html;
      if (cell.title && td.title !== cell.title) td.title = cell.title;
    });
  }

  function renderTable(rows) {
    const filtered =
      selectedType === "ALL"
        ? rows || []
        : (rows || []).filter((r) => r.option_type === selectedType);

    if (filtered.length === 0) {
      tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">No matching option rows. Click '+ Manual / CSV' to add rows or adjust filters.</td></tr>`;
      return;
    }

    const existingByKey = new Map();
    for (const tr of Array.from(tbody.children)) {
      if (tr.dataset && tr.dataset.key) {
        existingByKey.set(tr.dataset.key, tr);
      } else {
        tr.remove();
      }
    }

    const desiredKeys = new Set();
    filtered.forEach((row, index) => {
      const key = `${row.expiry}|${row.strike}|${row.option_type}`;
      desiredKeys.add(key);
      let tr = existingByKey.get(key);
      if (!tr) {
        tr = document.createElement("tr");
        tr.dataset.key = key;
      }
      updateRowElement(tr, row);

      const currentAtIdx = tbody.children[index];
      if (currentAtIdx !== tr) {
        tbody.insertBefore(tr, currentAtIdx || null);
      }
    });

    for (const [key, tr] of existingByKey.entries()) {
      if (!desiredKeys.has(key)) {
        tr.remove();
      }
    }
  }

  function updateStaleness(lastFetchIso, fallbackUpdatedIso) {
    const refIso = lastFetchIso || fallbackUpdatedIso;
    if (!refIso) {
      staleBadge.classList.add("hidden");
      return;
    }
    const refTime = new Date(refIso).getTime();
    if (Number.isNaN(refTime)) {
      staleBadge.classList.add("hidden");
      return;
    }
    const ageSeconds = (Date.now() - refTime) / 1000;
    const isStale = ageSeconds > 3 * getRefreshInterval();
    staleBadge.classList.toggle("hidden", !isStale);
  }

  function applyOptionsPayload(data) {
    marketBadge.textContent = data.market_label;
    marketBadge.className = `badge ${data.market_open ? "badge-open" : "badge-closed"}`;
    metaClosedNote.classList.toggle("hidden", data.market_open);

    const isSell = (data.side || selectedSide) === "SELL";
    if (thRoi) thRoi.textContent = isSell ? "ROI % (on margin)" : "ROI %";
    if (thMargin) thMargin.textContent = isSell ? "Margin (blocked)" : "Margin";
    if (metaSellScenario) {
      metaSellScenario.classList.toggle("hidden", !isSell);
      const scenLabel = (data.sell_scenario || "flat") === "adverse" ? "Adverse move" : "Stays flat";
      metaSellScenario.textContent = `SELL scenario: ${scenLabel}`;
    }

    renderExpiries(data.expiries, data.selected_expiry);

    if (!spotInput.value && data.nifty_spot !== null) {
      spotInput.value = data.nifty_spot;
    }
    updateTargetHint();

    const counts = data.counts || {};
    classSummary.textContent = `${counts.QUALIFIED || 0} Qualified / ${counts.PARTIAL || 0} Partial / ${counts.REJECTED || 0} Rejected`;

    metaSpot.textContent = data.nifty_spot !== null ? fmtNum(data.nifty_spot, 2) : "—";
    metaAtm.textContent = data.atm_strike !== null ? fmtInt(data.atm_strike) : "—";

    const rowUpdated = data.rows && data.rows.length > 0 ? data.rows[0].updated_at : null;
    const displayTime = data.last_fetch_time || rowUpdated;
    metaUpdated.textContent = fmtIST(displayTime);
    updateStaleness(data.last_fetch_time, rowUpdated);

    if (data.warning) {
      showAlert(data.warning, "error");
    }
    if (data.needs_relogin) {
      metaUpstox.textContent = "Re-login needed";
      upstoxLoginBtn.textContent = "Re-login Upstox";
    }

    renderTable(data.rows);
  }

  async function loadOptions() {
    clearAlert();
    updateTargetHint();
    try {
      const qs = buildQuery(false);
      const resp = await fetch(`/api/options${qs ? "?" + qs : ""}`);
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || `Failed to load options (${resp.status})`);
      }
      const data = await resp.json();
      applyOptionsPayload(data);
    } catch (err) {
      showAlert(err.message || "Unexpected error loading option chain.");
    }
  }

  async function refreshAuthStatus() {
    try {
      const resp = await fetch("/auth/status");
      if (!resp.ok) return;
      const st = await resp.json();
      if (!st.configured) {
        metaUpstox.textContent = "Manual Mode (.env keys unset)";
        upstoxLoginBtn.textContent = "Upstox Login";
      } else if (st.connected && !st.needs_relogin) {
        metaUpstox.textContent = `Connected (${st.token_date})`;
        upstoxLoginBtn.textContent = "Re-login Upstox";
      } else {
        metaUpstox.textContent = "Re-login required";
        upstoxLoginBtn.textContent = "Re-login Upstox";
      }
    } catch {
      metaUpstox.textContent = "Status unavailable";
    }
  }

  function connectWebSocket() {
    if (wsReconnectTimer) {
      clearTimeout(wsReconnectTimer);
      wsReconnectTimer = null;
    }
    if (ws) {
      ws.onclose = null;
      ws.close();
      ws = null;
    }

    const interval = getRefreshInterval();
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const qs = buildQuery(true);
    const url = `${proto}//${window.location.host}/ws/options${qs ? "?" + qs : ""}`;

    try {
      ws = new WebSocket(url);
      ws.onopen = () => {
        metaFeed.textContent = `Live WebSocket (${interval}s)`;
      };
      ws.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          applyOptionsPayload(data);
        } catch {
          // Ignore malformed frame
        }
      };
      ws.onclose = () => {
        metaFeed.textContent = "Reconnecting…";
        wsReconnectTimer = setTimeout(connectWebSocket, 3000);
      };
      ws.onerror = () => {
        metaFeed.textContent = "Manual / Polling fallback";
      };
    } catch {
      metaFeed.textContent = "Manual fallback";
    }
  }

  async function applyAndReconnect() {
    await loadOptions();
    connectWebSocket();
  }

  applyBtn.addEventListener("click", applyAndReconnect);
  expirySelect.addEventListener("change", applyAndReconnect);
  targetInput.addEventListener("input", updateTargetHint);

  refreshSelect.addEventListener("change", () => {
    localStorage.setItem(REFRESH_STORAGE_KEY, refreshSelect.value);
    connectWebSocket();
  });

  if (sellScenarioSelect) {
    sellScenarioSelect.addEventListener("change", applyAndReconnect);
  }

  typeButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      typeButtons.forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      selectedType = btn.dataset.type;
      loadOptions();
    });
  });

  sideButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      sideButtons.forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      selectedSide = btn.dataset.side;
      applyAndReconnect();
    });
  });

  classChips.forEach((chip) => {
    chip.addEventListener("click", () => {
      classChips.forEach((c) => c.classList.remove("active"));
      chip.classList.add("active");
      selectedClass = chip.dataset.class;
      applyAndReconnect();
    });
  });

  syncUpstoxBtn.addEventListener("click", async () => {
    clearAlert();
    try {
      const params = new URLSearchParams();
      if (expirySelect.value) params.set("expiry", expirySelect.value);
      const resp = await fetch(`/api/upstox/fetch${params.toString() ? "?" + params : ""}`, {
        method: "POST",
      });
      const body = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        const detail = body.detail || {};
        throw new Error(detail.message || body.detail || "Upstox sync failed.");
      }
      showAlert(`Synced ${body.saved} rows from Upstox (${body.expiry}).`, "info");
      await refreshAuthStatus();
      await loadOptions();
    } catch (err) {
      showAlert(err.message);
      await refreshAuthStatus();
    }
  });

  toggleEntryBtn.addEventListener("click", () => {
    entryPanel.classList.toggle("hidden");
  });

  manualForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAlert();
    const fd = new FormData(manualForm);
    const payload = {
      expiry: fd.get("expiry"),
      strike: Number(fd.get("strike")),
      option_type: fd.get("option_type"),
      ltp: fd.get("ltp") ? Number(fd.get("ltp")) : null,
      oi: fd.get("oi") ? Number(fd.get("oi")) : null,
      nifty_spot: fd.get("nifty_spot") ? Number(fd.get("nifty_spot")) : null,
    };

    try {
      const resp = await fetch("/api/options/manual", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || "Failed to save row.");
      }
      showAlert("Option row saved.", "info");
      await loadOptions();
    } catch (err) {
      showAlert(err.message);
    }
  });

  csvForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAlert();
    const fd = new FormData();
    if (csvFileInput.files && csvFileInput.files.length > 0) {
      fd.append("file", csvFileInput.files[0]);
    } else if (csvTextarea.value.trim()) {
      fd.append("csv_text", csvTextarea.value.trim());
    } else {
      showAlert("Paste CSV text or choose a CSV file first.");
      return;
    }

    try {
      const resp = await fetch("/api/options/csv", { method: "POST", body: fd });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail?.message || data.detail || "CSV import failed.");
      }
      const msg = `Imported ${data.saved} row(s).${data.skipped ? ` Skipped ${data.skipped} invalid row(s).` : ""}`;
      showAlert(msg, "info");
      await loadOptions();
    } catch (err) {
      showAlert(err.message);
    }
  });

  loadSampleBtn.addEventListener("click", async () => {
    clearAlert();
    const sample = [
      { expiry: "2026-12-10", strike: 25700, option_type: "CE", ltp: 195.0, oi: 98000, nifty_spot: 25810 },
      { expiry: "2026-12-10", strike: 25700, option_type: "PE", ltp: 39.5, oi: 145000, nifty_spot: 25810 },
      { expiry: "2026-12-10", strike: 25800, option_type: "CE", ltp: 127.0, oi: 185000, nifty_spot: 25810 },
      { expiry: "2026-12-10", strike: 25800, option_type: "PE", ltp: 68.3, oi: 172000, nifty_spot: 25810 },
      { expiry: "2026-12-10", strike: 25900, option_type: "CE", ltp: 74.0, oi: 210000, nifty_spot: 25810 },
      { expiry: "2026-12-10", strike: 25900, option_type: "PE", ltp: 118.0, oi: 92000, nifty_spot: 25810 },
    ];
    try {
      const resp = await fetch("/api/options/manual", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(sample),
      });
      if (!resp.ok) throw new Error("Failed to load sample data.");
      spotInput.value = "25810";
      targetInput.value = "26100";
      updateTargetHint();
      showAlert("Sample Nifty option chain loaded.", "info");
      await applyAndReconnect();
    } catch (err) {
      showAlert(err.message);
    }
  });

  clearDataBtn.addEventListener("click", async () => {
    clearAlert();
    try {
      const resp = await fetch("/api/options", { method: "DELETE" });
      if (!resp.ok) throw new Error("Failed to clear data.");
      showAlert("Cleared saved option rows.", "info");
      await loadOptions();
    } catch (err) {
      showAlert(err.message);
    }
  });

  const urlParams = new URLSearchParams(window.location.search);
  if (urlParams.get("auth") === "ok") {
    showAlert("Upstox login successful for today.", "info");
  } else if (urlParams.get("auth_error")) {
    showAlert(`Upstox login failed: ${urlParams.get("auth_error")}`);
  }

  updateTargetHint();
  refreshAuthStatus();
  loadOptions().then(connectWebSocket);
})();
