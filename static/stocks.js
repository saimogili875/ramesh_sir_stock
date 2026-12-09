(() => {
  const stockSelect = document.getElementById("stock-select");
  const spotInput = document.getElementById("stock-spot-input");
  const targetInput = document.getElementById("stock-target-input");
  const maxSpInput = document.getElementById("stock-max-sp");
  const targetHint = document.getElementById("stock-target-hint");
  const beMinInput = document.getElementById("stock-be-min");
  const roiMinInput = document.getElementById("stock-roi-min");
  const applyBtn = document.getElementById("stock-apply-btn");
  const quickSampleBtn = document.getElementById("stock-quick-sample-btn");
  const toggleEntryBtn = document.getElementById("stock-toggle-entry-btn");
  const entryPanel = document.getElementById("stock-entry-panel");
  const tbody = document.getElementById("stock-tbody");
  const alertBanner = document.getElementById("alert-banner");
  const marketBadge = document.getElementById("market-badge");
  const metaFeed = document.getElementById("stock-meta-feed");
  const metaUpdated = document.getElementById("stock-meta-updated");
  const closedNote = document.getElementById("stock-closed-note");
  const classSummary = document.getElementById("stock-class-summary");

  const typeButtons = document.querySelectorAll("#stock-type-toggle .toggle-btn");
  const sideButtons = document.querySelectorAll("#stock-side-toggle .toggle-btn");
  const classChips = document.querySelectorAll("#stock-class-chips .chip");

  const manualForm = document.getElementById("stock-manual-form");
  const csvForm = document.getElementById("stock-csv-form");
  const csvFileInput = document.getElementById("stock-csv-file");
  const csvTextarea = document.getElementById("stock-csv-textarea");
  const sampleBtn = document.getElementById("stock-sample-btn");
  const clearBtn = document.getElementById("stock-clear-btn");

  let selectedType = "ALL";
  let selectedSide = "BUY";
  let selectedClass = "ALL";
  let ws = null;
  let wsReconnectTimer = null;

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

  function buildQuery() {
    const params = new URLSearchParams();
    if (stockSelect.value && stockSelect.value !== "ALL") params.set("symbol", stockSelect.value);
    if (spotInput.value) params.set("spot_price", spotInput.value);
    if (targetInput.value) params.set("target_price", targetInput.value);
    if (beMinInput.value !== "") params.set("be_min", beMinInput.value);
    if (roiMinInput.value !== "") params.set("roi_min", roiMinInput.value);
    params.set("side", selectedSide);
    if (selectedClass !== "ALL") params.set("classification", selectedClass);
    return params.toString();
  }

  function renderSymbols(symbols, selected) {
    const current = selected || stockSelect.value || "ALL";
    stockSelect.innerHTML = "";
    const allOpt = document.createElement("option");
    allOpt.value = "ALL";
    allOpt.textContent = "All Stocks";
    stockSelect.appendChild(allOpt);
    for (const sym of symbols || []) {
      const opt = document.createElement("option");
      opt.value = sym;
      opt.textContent = sym;
      if (sym === current) opt.selected = true;
      stockSelect.appendChild(opt);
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

  function renderTable(rows) {
    tbody.innerHTML = "";
    const maxSp = maxSpInput && maxSpInput.value ? Number(maxSpInput.value) : null;
    const filtered = (rows || []).filter((r) => {
      if (selectedType !== "ALL" && r.option_type !== selectedType) return false;
      if (maxSp !== null && !Number.isNaN(maxSp) && r.strike > maxSp) return false;
      return true;
    });

    if (filtered.length === 0) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 9;
      td.className = "empty-cell";
      td.textContent = "No matching stock option rows. Click '+ Manual / CSV' or load sample stocks.";
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }

    for (const row of filtered) {
      const tr = document.createElement("tr");
      const { rowClass, badgeClass } = classificationMeta(row.classification);
      tr.classList.add(rowClass);

      const roiClass =
        row.roi_pct === null || row.roi_pct === undefined
          ? ""
          : row.roi_pct >= 0
          ? "pos"
          : "neg";

      tr.innerHTML = `
        <td><strong>${row.symbol}</strong></td>
        <td class="num">${fmtInt(row.strike)}</td>
        <td>${row.option_type}</td>
        <td class="num">${fmtNum(row.ltp, 2)}</td>
        <td class="num">${fmtNum(row.break_even, 2)}</td>
        <td class="num">${row.be_pct !== null && row.be_pct !== undefined ? fmtNum(row.be_pct, 2) + "%" : "—"}</td>
        <td class="num ${roiClass}">${row.roi_pct !== null && row.roi_pct !== undefined ? fmtNum(row.roi_pct, 1) + "%" : "—"}</td>
        <td class="num">${row.margin !== null && row.margin !== undefined ? "₹" + fmtNum(row.margin, 2) : "—"}</td>
        <td><span class="badge ${badgeClass}">${row.classification}</span></td>
      `;
      tbody.appendChild(tr);
    }
  }

  function applyPayload(data) {
    marketBadge.textContent = data.market_label;
    marketBadge.className = `badge ${data.market_open ? "badge-open" : "badge-closed"}`;
    closedNote.classList.toggle("hidden", data.market_open);

    renderSymbols(data.symbols, data.selected_symbol);
    updateTargetHint();

    const counts = data.counts || {};
    classSummary.textContent = `${counts.QUALIFIED || 0} Qualified / ${counts.PARTIAL || 0} Partial / ${counts.REJECTED || 0} Rejected`;

    const latestUpdate =
      data.rows && data.rows.length > 0
        ? new Date(data.rows[0].updated_at).toLocaleString()
        : "—";
    metaUpdated.textContent = latestUpdate;

    renderTable(data.rows);
  }

  async function loadStocks() {
    clearAlert();
    updateTargetHint();
    try {
      const qs = buildQuery();
      const resp = await fetch(`/api/stocks/options${qs ? "?" + qs : ""}`);
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || "Failed to load stock options.");
      }
      const data = await resp.json();
      applyPayload(data);
    } catch (err) {
      showAlert(err.message);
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
    const url = `${proto}//${window.location.host}/ws/stocks${qs ? "?" + qs : ""}`;

    try {
      ws = new WebSocket(url);
      ws.onopen = () => {
        metaFeed.textContent = "Live WebSocket (5s)";
      };
      ws.onmessage = (event) => {
        try {
          applyPayload(JSON.parse(event.data));
        } catch {
          // Ignore malformed frame
        }
      };
      ws.onclose = () => {
        metaFeed.textContent = "Reconnecting…";
        wsReconnectTimer = setTimeout(connectWebSocket, 5000);
      };
      ws.onerror = () => {
        metaFeed.textContent = "Manual fallback";
      };
    } catch {
      metaFeed.textContent = "Manual fallback";
    }
  }

  async function applyAndReconnect() {
    await loadStocks();
    connectWebSocket();
  }

  applyBtn.addEventListener("click", applyAndReconnect);
  stockSelect.addEventListener("change", applyAndReconnect);
  targetInput.addEventListener("input", updateTargetHint);

  typeButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      typeButtons.forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      selectedType = btn.dataset.type;
      loadStocks();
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

  toggleEntryBtn.addEventListener("click", () => {
    entryPanel.classList.toggle("hidden");
  });

  manualForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAlert();
    const fd = new FormData(manualForm);
    const payload = {
      symbol: fd.get("symbol"),
      expiry: fd.get("expiry"),
      strike: Number(fd.get("strike")),
      option_type: fd.get("option_type"),
      ltp: fd.get("ltp") ? Number(fd.get("ltp")) : null,
      spot_price: fd.get("spot_price") ? Number(fd.get("spot_price")) : null,
      lot_size: fd.get("lot_size") ? Number(fd.get("lot_size")) : 65,
    };
    try {
      const resp = await fetch("/api/stocks/manual", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) throw new Error("Failed to save stock row.");
      showAlert("Stock option row saved.", "info");
      await loadStocks();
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
      const resp = await fetch("/api/stocks/csv", { method: "POST", body: fd });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail?.message || data.detail || "CSV import failed.");
      showAlert(`Imported ${data.saved} stock row(s).`, "info");
      await loadStocks();
    } catch (err) {
      showAlert(err.message);
    }
  });

  async function loadSampleStocks() {
    clearAlert();
    const sample = [
      { symbol: "RELIANCE", expiry: "2026-12-31", strike: 1400, option_type: "CE", ltp: 45, spot_price: 1280, lot_size: 500 },
      { symbol: "RELIANCE", expiry: "2026-12-31", strike: 1300, option_type: "CE", ltp: 38, spot_price: 1280, lot_size: 500 },
      { symbol: "TCS", expiry: "2026-12-31", strike: 4500, option_type: "CE", ltp: 80, spot_price: 4000, lot_size: 175 },
      { symbol: "TCS", expiry: "2026-12-31", strike: 3900, option_type: "PE", ltp: 52, spot_price: 4000, lot_size: 175 },
      { symbol: "HDFCBANK", expiry: "2026-12-31", strike: 1800, option_type: "CE", ltp: null, spot_price: 1750, lot_size: 550 },
    ];
    try {
      const resp = await fetch("/api/stocks/manual", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(sample),
      });
      if (!resp.ok) throw new Error("Failed to load sample stocks.");
      targetInput.value = "1600";
      updateTargetHint();
      showAlert("Sample stock options loaded.", "info");
      await applyAndReconnect();
    } catch (err) {
      showAlert(err.message);
    }
  }

  sampleBtn.addEventListener("click", loadSampleStocks);
  if (quickSampleBtn) {
    quickSampleBtn.addEventListener("click", loadSampleStocks);
  }

  clearBtn.addEventListener("click", async () => {
    clearAlert();
    try {
      const resp = await fetch("/api/stocks", { method: "DELETE" });
      if (!resp.ok) throw new Error("Failed to clear stock rows.");
      showAlert("Cleared stock rows.", "info");
      await loadStocks();
    } catch (err) {
      showAlert(err.message);
    }
  });

  updateTargetHint();
  loadStocks().then(connectWebSocket);
})();
