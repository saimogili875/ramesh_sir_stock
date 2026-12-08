(() => {
  const expirySelect = document.getElementById("expiry-select");
  const spotInput = document.getElementById("spot-input");
  const targetInput = document.getElementById("target-input");
  const lotInput = document.getElementById("lot-input");
  const applyBtn = document.getElementById("apply-btn");
  const toggleEntryBtn = document.getElementById("toggle-entry-btn");
  const entryPanel = document.getElementById("entry-panel");
  const tbody = document.getElementById("options-tbody");
  const alertBanner = document.getElementById("alert-banner");
  const marketBadge = document.getElementById("market-badge");
  const metaSpot = document.getElementById("meta-spot");
  const metaAtm = document.getElementById("meta-atm");
  const metaUpdated = document.getElementById("meta-updated");
  const metaFeed = document.getElementById("meta-feed");
  const metaUpstox = document.getElementById("meta-upstox");
  const metaClosedNote = document.getElementById("meta-closed-note");
  const syncUpstoxBtn = document.getElementById("sync-upstox-btn");
  const upstoxLoginBtn = document.getElementById("upstox-login-btn");

  let ws = null;
  let wsReconnectTimer = null;

  const manualForm = document.getElementById("manual-form");
  const csvForm = document.getElementById("csv-form");
  const csvFileInput = document.getElementById("csv-file-input");
  const csvTextarea = document.getElementById("csv-textarea");
  const loadSampleBtn = document.getElementById("load-sample-btn");
  const clearDataBtn = document.getElementById("clear-data-btn");

  function showAlert(message, kind = "error") {
    alertBanner.textContent = message;
    alertBanner.className = `alert ${kind === "info" ? "alert-info" : "alert-error"}`;
  }

  function clearAlert() {
    alertBanner.textContent = "";
    alertBanner.className = "alert hidden";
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

  function buildQuery() {
    const params = new URLSearchParams();
    if (expirySelect.value) params.set("expiry", expirySelect.value);
    if (spotInput.value) params.set("nifty_spot", spotInput.value);
    if (targetInput.value) params.set("target_nifty", targetInput.value);
    if (lotInput.value) params.set("lot_size", lotInput.value);
    return params.toString();
  }

  function renderExpiries(expiries, selected) {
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

  function renderTable(rows) {
    tbody.innerHTML = "";
    if (!rows || rows.length === 0) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 9;
      td.className = "empty-cell";
      td.textContent = "No option data saved yet. Click '+ Manual / CSV' to add rows or load sample data.";
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }

    for (const row of rows) {
      const tr = document.createElement("tr");
      if (row.is_atm) {
        tr.classList.add("row-atm");
      } else if (row.moneyness === "ITM") {
        tr.classList.add("row-itm");
      } else if (row.moneyness === "OTM") {
        tr.classList.add("row-otm");
      }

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

      const profitClass =
        row.profit === null || row.profit === undefined
          ? ""
          : row.profit >= 0
          ? "pos"
          : "neg";

      tr.innerHTML = `
        <td><strong>${fmtInt(row.strike)}</strong></td>
        <td>${row.option_type}</td>
        <td><span class="badge ${zoneClass}">${row.moneyness ?? "—"}</span></td>
        <td class="num">${fmtNum(row.ltp, 2)}</td>
        <td class="num">${fmtInt(row.oi)}</td>
        <td class="num">${fmtNum(row.break_even, 2)}</td>
        <td class="num ${roiClass}">${row.roi_pct !== null && row.roi_pct !== undefined ? fmtNum(row.roi_pct, 1) + "%" : "—"}</td>
        <td class="num">${fmtNum(row.cost, 2)}</td>
        <td class="num ${profitClass}">${fmtNum(row.profit, 2)}</td>
      `;
      tbody.appendChild(tr);
    }
  }

  function applyOptionsPayload(data) {
    marketBadge.textContent = data.market_label;
    marketBadge.className = `badge ${data.market_open ? "badge-open" : "badge-closed"}`;
    metaClosedNote.classList.toggle("hidden", data.market_open);

    renderExpiries(data.expiries, data.selected_expiry);

    if (!spotInput.value && data.nifty_spot !== null) {
      spotInput.value = data.nifty_spot;
    }
    if (!targetInput.value && data.target_nifty !== null) {
      targetInput.value = data.target_nifty;
    }

    metaSpot.textContent = data.nifty_spot !== null ? fmtNum(data.nifty_spot, 2) : "—";
    metaAtm.textContent = data.atm_strike !== null ? fmtInt(data.atm_strike) : "—";

    const latestUpdate =
      data.rows && data.rows.length > 0
        ? new Date(data.rows[0].updated_at).toLocaleString()
        : "—";
    metaUpdated.textContent = latestUpdate;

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
    try {
      const qs = buildQuery();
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

    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const qs = buildQuery();
    const url = `${proto}//${window.location.host}/ws/options${qs ? "?" + qs : ""}`;

    try {
      ws = new WebSocket(url);
      ws.onopen = () => {
        metaFeed.textContent = "Live WebSocket (5s)";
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
        wsReconnectTimer = setTimeout(connectWebSocket, 5000);
      };
      ws.onerror = () => {
        metaFeed.textContent = "Manual / Polling fallback";
      };
    } catch {
      metaFeed.textContent = "Manual fallback";
    }
  }

  applyBtn.addEventListener("click", async () => {
    await loadOptions();
    connectWebSocket();
  });
  expirySelect.addEventListener("change", async () => {
    await loadOptions();
    connectWebSocket();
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
      showAlert("Sample Nifty option chain loaded.", "info");
      await loadOptions();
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

  refreshAuthStatus();
  loadOptions().then(connectWebSocket);
})();
