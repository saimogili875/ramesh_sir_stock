(() => {
  const stockSelect = document.getElementById("stock-select");
  const expirySelect = document.getElementById("stock-expiry-select");
  const spotInput = document.getElementById("stock-spot-input");
  const resetSpotLink = document.getElementById("stock-reset-spot");
  const targetInput = document.getElementById("stock-target-input");
  const defaultMoveInput = document.getElementById("stock-default-move");
  const maxStrikeInput = document.getElementById("stock-max-strike");
  const maxCostInput = document.getElementById("stock-max-cost");
  const beMinInput = document.getElementById("stock-be-min");
  const roiMinInput = document.getElementById("stock-roi-min");
  const applyBtn = document.getElementById("stock-apply-btn");
  const includePartialCheckbox = document.getElementById("stock-include-partial");
  const quickSampleBtn = document.getElementById("stock-quick-sample-btn");
  const toggleEntryBtn = document.getElementById("stock-toggle-entry-btn");
  const entryPanel = document.getElementById("stock-entry-panel");
  const tbody = document.getElementById("stock-tbody");
  const alertBanner = document.getElementById("alert-banner");
  const marketBadge = document.getElementById("market-badge");
  const metaFeed = document.getElementById("stock-meta-feed");
  const metaUpdated = document.getElementById("stock-meta-updated");
  const shortlistLine = document.getElementById("stock-shortlist-line");
  const spotNote = document.getElementById("stock-spot-note");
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
  let debounceTimer = null;
  let lastSymbolsKey = "";
  let lastExpiriesKey = "";

  function showAlert(message, kind = "error") {
    alertBanner.textContent = message;
    alertBanner.className = `alert ${kind === "info" ? "alert-info" : "alert-error"}`;
  }

  function clearAlert() {
    alertBanner.textContent = "";
    alertBanner.className = "alert hidden";
  }

  function syncStockLockState() {
    const singleStock = Boolean(stockSelect.value && stockSelect.value !== "ALL");
    spotInput.disabled = !singleStock;
    targetInput.disabled = !singleStock;
    if (!singleStock) {
      spotInput.value = "";
      targetInput.value = "";
      spotInput.title = "Select a stock first";
      targetInput.title = "Select a stock first";
      spotInput.placeholder = "Select a stock first";
      targetInput.placeholder = "Select a stock first";
    } else {
      spotInput.title = "Override spot price for selected stock";
      targetInput.title = "Optional target price for selected stock";
      spotInput.placeholder = "Use saved spot";
      targetInput.placeholder = "Optional target";
    }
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

  function newestUpdatedAt(rows) {
    let newestIso = null;
    let newestMs = -1;
    for (const r of rows || []) {
      if (!r.updated_at) continue;
      const ms = new Date(r.updated_at).getTime();
      if (!Number.isNaN(ms) && ms > newestMs) {
        newestMs = ms;
        newestIso = r.updated_at;
      }
    }
    return newestIso;
  }

  function buildQuery() {
    const params = new URLSearchParams();
    const singleStock = Boolean(stockSelect.value && stockSelect.value !== "ALL");
    if (singleStock) {
      params.set("symbol", stockSelect.value);
      if (spotInput.value) params.set("spot_price", spotInput.value);
      if (targetInput.value) params.set("target_price", targetInput.value);
    }
    if (expirySelect.value) params.set("expiry", expirySelect.value);
    if (defaultMoveInput.value !== "") params.set("default_move_pct", defaultMoveInput.value);
    if (maxStrikeInput.value) params.set("max_strike", maxStrikeInput.value);
    if (maxCostInput.value) params.set("max_cost", maxCostInput.value);
    if (beMinInput.value !== "") params.set("be_min", beMinInput.value);
    if (roiMinInput.value !== "") params.set("roi_min", roiMinInput.value);
    params.set("option_type", selectedType);
    params.set("side", selectedSide);
    if (selectedClass !== "ALL") params.set("classification", selectedClass);
    return params.toString();
  }

  function renderSymbols(symbols, selected) {
    const list = symbols || [];
    const key = list.join(",");
    if (key === lastSymbolsKey) return;
    lastSymbolsKey = key;

    const current = selected || stockSelect.value || "ALL";
    stockSelect.innerHTML = "";
    const allOpt = document.createElement("option");
    allOpt.value = "ALL";
    allOpt.textContent = "All Stocks";
    stockSelect.appendChild(allOpt);
    for (const sym of list) {
      const opt = document.createElement("option");
      opt.value = sym;
      opt.textContent = sym;
      if (sym === current) opt.selected = true;
      stockSelect.appendChild(opt);
    }
    syncStockLockState();
  }

  function renderExpiries(expiries, selected) {
    const list = expiries || [];
    const key = `${list.join(",")}|${selected || ""}`;
    if (key === lastExpiriesKey) return;
    lastExpiriesKey = key;

    expirySelect.innerHTML = "";
    if (list.length === 0) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No expiries yet";
      expirySelect.appendChild(opt);
      return;
    }
    for (const exp of list) {
      const opt = document.createElement("option");
      opt.value = exp;
      opt.textContent = exp;
      if (exp === selected) opt.selected = true;
      expirySelect.appendChild(opt);
    }
    const allExp = document.createElement("option");
    allExp.value = "ALL";
    allExp.textContent = "All Expiries";
    if (selected === null && expirySelect.value === "ALL") allExp.selected = true;
    expirySelect.appendChild(allExp);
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

  function setCellText(td, text, cls) {
    if (td.className !== cls) td.className = cls;
    if (td.textContent !== text) td.textContent = text;
  }

  function updateRowElement(tr, row) {
    const { rowClass, badgeClass } = classificationMeta(row.classification);
    if (tr.className !== rowClass) tr.className = rowClass;

    while (tr.children.length < 10) {
      tr.appendChild(document.createElement("td"));
    }
    const cells = tr.children;

    // 0: Stock (XSS-safe textContent)
    cells[0].className = "";
    let strong = cells[0].querySelector("strong");
    if (!strong) {
      cells[0].textContent = "";
      strong = document.createElement("strong");
      cells[0].appendChild(strong);
    }
    if (strong.textContent !== row.symbol) strong.textContent = row.symbol;

    // 1: Expiry
    setCellText(cells[1], row.expiry, "");
    // 2: SP
    setCellText(cells[2], fmtInt(row.strike), "num");
    // 3: CE/PE
    setCellText(cells[3], row.option_type, "");
    // 4: LTP
    setCellText(cells[4], fmtNum(row.ltp, 2), "num");
    // 5: BE
    setCellText(cells[5], fmtNum(row.break_even, 2), "num");
    // 6: BE %
    setCellText(
      cells[6],
      row.be_pct !== null && row.be_pct !== undefined ? fmtNum(row.be_pct, 2) + "%" : "—",
      "num"
    );
    // 7: ROI %
    const roiClass =
      row.roi_pct === null || row.roi_pct === undefined
        ? "num"
        : row.roi_pct >= 0
        ? "num pos"
        : "num neg";
    setCellText(
      cells[7],
      row.roi_pct !== null && row.roi_pct !== undefined ? fmtNum(row.roi_pct, 1) + "%" : "—",
      roiClass
    );
    // 8: Margin
    let marginText = "—";
    if (row.margin !== null && row.margin !== undefined) {
      marginText = "₹" + fmtNum(row.margin, 2);
    } else if (selectedSide === "SELL") {
      marginText = "Needs Upstox margin";
    }
    setCellText(cells[8], marginText, "num");

    // 9: Class + optional no_data_reason (XSS-safe)
    cells[9].className = "";
    let badge = cells[9].querySelector("span.badge");
    if (!badge) {
      cells[9].textContent = "";
      badge = document.createElement("span");
      cells[9].appendChild(badge);
    }
    const nextBadgeClass = `badge ${badgeClass}`;
    if (badge.className !== nextBadgeClass) badge.className = nextBadgeClass;
    if (badge.textContent !== row.classification) badge.textContent = row.classification;

    let reasonEl = cells[9].querySelector("div.no-data-reason");
    if (row.no_data_reason) {
      if (!reasonEl) {
        reasonEl = document.createElement("div");
        reasonEl.className = "muted small-text no-data-reason";
        cells[9].appendChild(reasonEl);
      }
      if (reasonEl.textContent !== row.no_data_reason) {
        reasonEl.textContent = row.no_data_reason;
      }
    } else if (reasonEl) {
      reasonEl.remove();
    }
  }

  function renderTable(rows) {
    const list = rows || [];
    if (list.length === 0) {
      tbody.innerHTML = "";
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 10;
      td.className = "empty-cell";
      td.textContent = "No matching stock option rows. Click '+ Manual / CSV' or Load Sample Stocks.";
      tr.appendChild(td);
      tbody.appendChild(tr);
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
    list.forEach((row, index) => {
      const key = `${row.symbol}|${row.expiry}|${row.strike}|${row.option_type}`;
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

  function applyPayload(data) {
    marketBadge.textContent = data.market_label;
    marketBadge.className = `badge ${data.market_open ? "badge-open" : "badge-closed"}`;
    closedNote.classList.toggle("hidden", data.market_open);
    metaFeed.textContent = "Saved data (manual/CSV)";

    renderSymbols(data.symbols, data.selected_symbol);
    renderExpiries(data.expiries, data.selected_expiry);

    const counts = data.counts || {};
    classSummary.textContent = `${counts.QUALIFIED || 0} Qualified / ${counts.PARTIAL || 0} Partial / ${counts.REJECTED || 0} Rejected`;

    const shownCount = (data.rows || []).length;
    const totalMatching = data.total_matching ?? shownCount;
    shortlistLine.textContent = `${shownCount} contracts shortlisted from ${totalMatching}`;

    const newestIso = newestUpdatedAt(data.rows);
    const formattedIst = fmtIST(newestIso);
    metaUpdated.textContent = formattedIst;
    spotNote.textContent = `Spot as of ${formattedIst}`;

    renderTable(data.rows);
  }

  async function loadStocks() {
    clearAlert();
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
        metaFeed.textContent = "Saved data (manual/CSV)";
      };
      ws.onmessage = (event) => {
        try {
          applyPayload(JSON.parse(event.data));
        } catch {
          // Ignore malformed frame
        }
      };
      ws.onclose = () => {
        wsReconnectTimer = setTimeout(connectWebSocket, 5000);
      };
    } catch {
      metaFeed.textContent = "Saved data (manual/CSV)";
    }
  }

  async function applyAndReconnect() {
    await loadStocks();
    connectWebSocket();
  }

  function scheduleAutoApply() {
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(applyAndReconnect, 300);
  }

  function setActiveClassChip(clsValue) {
    selectedClass = clsValue;
    classChips.forEach((c) => {
      c.classList.toggle("active", c.dataset.class === clsValue);
    });
  }

  // Shortlist button: show QUALIFIED (or QUALIFIED,PARTIAL if Include PARTIAL is checked)
  applyBtn.addEventListener("click", () => {
    const nextCls = includePartialCheckbox.checked ? "QUALIFIED,PARTIAL" : "QUALIFIED";
    setActiveClassChip(nextCls);
    applyAndReconnect();
  });

  includePartialCheckbox.addEventListener("change", () => {
    if (selectedClass === "QUALIFIED" || selectedClass === "QUALIFIED,PARTIAL") {
      setActiveClassChip(includePartialCheckbox.checked ? "QUALIFIED,PARTIAL" : "QUALIFIED");
      applyAndReconnect();
    }
  });

  stockSelect.addEventListener("change", () => {
    syncStockLockState();
    applyAndReconnect();
  });

  expirySelect.addEventListener("change", applyAndReconnect);

  resetSpotLink.addEventListener("click", (e) => {
    e.preventDefault();
    spotInput.value = "";
    applyAndReconnect();
  });

  [spotInput, targetInput, defaultMoveInput, maxStrikeInput, maxCostInput, beMinInput, roiMinInput].forEach(
    (input) => {
      input.addEventListener("input", scheduleAutoApply);
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          if (debounceTimer) clearTimeout(debounceTimer);
          applyAndReconnect();
        }
      });
    }
  );

  typeButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      typeButtons.forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      selectedType = btn.dataset.type;
      applyAndReconnect();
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
      setActiveClassChip(chip.dataset.class);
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
    const lotRaw = fd.get("lot_size");
    const payload = {
      symbol: fd.get("symbol"),
      expiry: fd.get("expiry"),
      strike: Number(fd.get("strike")),
      option_type: fd.get("option_type"),
      ltp: fd.get("ltp") ? Number(fd.get("ltp")) : null,
      spot_price: fd.get("spot_price") ? Number(fd.get("spot_price")) : null,
      lot_size: lotRaw ? Number(lotRaw) : null,
    };
    try {
      const resp = await fetch("/api/stocks/manual", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || "Failed to save stock row.");
      }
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
      { symbol: "RELIANCE", expiry: "2026-12-31", strike: 1300, option_type: "PE", ltp: 38, spot_price: 1280, lot_size: 500 },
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
      // Do not set a single hardcoded target for all stocks; let Default move % compute directional targets
      targetInput.value = "";
      showAlert("Sample stock options loaded.", "info");
      await applyAndReconnect();
    } catch (err) {
      showAlert(err.message);
    }
  }

  sampleBtn.addEventListener("click", loadSampleStocks);
  quickSampleBtn.addEventListener("click", loadSampleStocks);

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

  syncStockLockState();
  loadStocks().then(connectWebSocket);
})();
