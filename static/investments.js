(() => {
  const COLORS = ["#3b82f6", "#4ade80", "#fbbf24", "#f87171", "#a78bfa"];

  const alertBanner = document.getElementById("alert-banner");
  const modeToggle = document.getElementById("inv-mode-toggle");
  const viewToggle = document.getElementById("inv-view-toggle");
  const syncBtn = document.getElementById("inv-sync-btn");
  const addToggleBtn = document.getElementById("inv-add-toggle-btn");
  const wlAddToggleBtn = document.getElementById("wl-add-toggle-btn");

  const wlToolbar = document.getElementById("wl-toolbar");
  const wlListSelect = document.getElementById("wl-list-select");
  const wlNewListInput = document.getElementById("wl-new-list-input");
  const wlCreateListBtn = document.getElementById("wl-create-list-btn");
  const wlForm = document.getElementById("wl-form");
  const wlFormList = document.getElementById("wl-form-list");
  const wlItemType = document.getElementById("wl-item-type");
  const wlSymbol = document.getElementById("wl-symbol");
  const wlExpiry = document.getElementById("wl-expiry");
  const wlStrike = document.getElementById("wl-strike");
  const wlOptionType = document.getElementById("wl-option-type");
  const wlNote = document.getElementById("wl-note");
  const wlCancelBtn = document.getElementById("wl-cancel-btn");

  const alertForm = document.getElementById("alert-form");
  const alertItemKind = document.getElementById("alert-item-kind");
  const alertItemId = document.getElementById("alert-item-id");
  const alertFormTitle = document.getElementById("alert-form-title");
  const alertLossPct = document.getElementById("alert-loss-pct");
  const alertPriceSource = document.getElementById("alert-price-source");
  const alertTargetPrice = document.getElementById("alert-target-price");
  const alertStopLoss = document.getElementById("alert-stop-loss");
  const alertExpiryDays = document.getElementById("alert-expiry-days");
  const alertEnabled = document.getElementById("alert-enabled");
  const alertCancelBtn = document.getElementById("alert-cancel-btn");
  const alertsListEl = document.getElementById("inv-alerts-list");

  const form = document.getElementById("inv-form");
  const editIdInput = document.getElementById("inv-edit-id");
  const symbolInput = document.getElementById("inv-symbol");
  const expiryInput = document.getElementById("inv-expiry");
  const strikeInput = document.getElementById("inv-strike");
  const optionTypeInput = document.getElementById("inv-option-type");
  const sideInput = document.getElementById("inv-side");
  const entryDateInput = document.getElementById("inv-entry-date");
  const entryPriceInput = document.getElementById("inv-entry-price");
  const lotsInput = document.getElementById("inv-lots");
  const lotSizeInput = document.getElementById("inv-lot-size");
  const marginInput = document.getElementById("inv-margin");
  const noteInput = document.getElementById("inv-note");
  const cancelBtn = document.getElementById("inv-cancel-btn");

  const closeForm = document.getElementById("inv-close-form");
  const closeIdInput = document.getElementById("inv-close-id");
  const closeTitleEl = document.getElementById("inv-close-title");
  const exitDateInput = document.getElementById("inv-exit-date");
  const exitPriceInput = document.getElementById("inv-exit-price");
  const closeCancelBtn = document.getElementById("inv-close-cancel-btn");

  const boxSection = document.getElementById("inv-box-section");
  const boxGrid = document.getElementById("inv-box-grid");
  const tableSection = document.getElementById("inv-table-section");
  const tableBody = document.getElementById("inv-table-tbody");

  const metricToggle = document.getElementById("inv-metric-toggle");
  const rangeToggle = document.getElementById("inv-range-toggle");
  const chartHint = document.getElementById("inv-chart-hint");
  const legendEl = document.getElementById("inv-legend");
  const svgWrap = document.getElementById("inv-svg-wrap");
  const svgEl = document.getElementById("inv-svg");
  const tooltipEl = document.getElementById("inv-tooltip");

  let state = { investments: [], snapshots: {} };
  let wlState = { watchlists: [], items: [], snapshots: {} };
  let alertState = { rules: [], events: [] };
  let activeMode = "investments";
  let selectedIds = [];
  let wlSelectedIds = [];
  let currentView = "box";
  let currentMetric = "pnl_pct";
  let metricManuallyChosen = false;
  let currentRange = "ALL";

  function todayIso() {
    const now = new Date();
    const ist = new Date(now.toLocaleString("en-US", { timeZone: "Asia/Kolkata" }));
    const y = ist.getFullYear();
    const m = String(ist.getMonth() + 1).padStart(2, "0");
    const d = String(ist.getDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
  }

  function showAlert(msg, kind = "error") {
    alertBanner.textContent = msg;
    alertBanner.className = `alert ${kind === "info" ? "alert-info" : "alert-error"}`;
  }

  function clearAlert() {
    alertBanner.className = "alert hidden";
    alertBanner.textContent = "";
  }

  function fmtNum(v, dec = 2) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "No data";
    return Number(v).toLocaleString("en-IN", {
      minimumFractionDigits: dec,
      maximumFractionDigits: dec,
    });
  }

  function fmtPnlRs(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "No data";
    const num = Number(v);
    const sign = num > 0 ? "+" : num < 0 ? "-" : "";
    return `${sign}₹${fmtNum(Math.abs(num), 2)}`;
  }

  function fmtPct(v) {
    if (v === null || v === undefined || Number.isNaN(Number(v))) return "No data";
    const num = Number(v);
    const sign = num > 0 ? "+" : num < 0 ? "-" : "";
    return `${sign}${fmtNum(Math.abs(num), 2)}%`;
  }

  function invLabel(inv) {
    return `${inv.symbol} ${Number(inv.strike)} ${inv.option_type} (${inv.side})`;
  }

  function resetForm() {
    editIdInput.value = "";
    symbolInput.value = "";
    expiryInput.value = todayIso();
    strikeInput.value = "";
    optionTypeInput.value = "CE";
    sideInput.value = "BUY";
    entryDateInput.value = todayIso();
    entryPriceInput.value = "";
    lotsInput.value = "1";
    lotSizeInput.value = "";
    marginInput.value = "";
    noteInput.value = "";
    marginInput.disabled = false;
  }

  function openAddForm() {
    closeForm.classList.add("hidden");
    resetForm();
    form.classList.remove("hidden");
    symbolInput.focus();
  }

  function openEditForm(inv) {
    closeForm.classList.add("hidden");
    editIdInput.value = String(inv.id);
    symbolInput.value = inv.symbol;
    expiryInput.value = inv.expiry;
    strikeInput.value = String(inv.strike);
    optionTypeInput.value = inv.option_type;
    sideInput.value = inv.side;
    entryDateInput.value = inv.entry_date;
    entryPriceInput.value = String(inv.entry_price);
    lotsInput.value = String(inv.lots);
    lotSizeInput.value = String(inv.lot_size);
    marginInput.value = inv.margin !== null && inv.margin !== undefined ? String(inv.margin) : "";
    noteInput.value = inv.note || "";
    form.classList.remove("hidden");
    symbolInput.focus();
  }

  function openCloseForm(inv) {
    form.classList.add("hidden");
    closeIdInput.value = String(inv.id);
    closeTitleEl.textContent = `Close ${invLabel(inv)}`;
    exitDateInput.value = todayIso();
    exitPriceInput.value =
      inv.current_price !== null && inv.current_price !== undefined
        ? String(inv.current_price)
        : String(inv.entry_price);
    closeForm.classList.remove("hidden");
    exitPriceInput.focus();
  }

  function setActiveMetricBtn(metric) {
    currentMetric = metric;
    for (const btn of metricToggle.querySelectorAll(".toggle-btn")) {
      btn.classList.toggle("active", btn.dataset.metric === metric);
    }
  }

  function syncSelectedDefaults() {
    const validSet = new Set(state.investments.map((i) => i.id));
    selectedIds = selectedIds.filter((id) => validSet.has(id));
    if (selectedIds.length === 0 && state.investments.length > 0) {
      selectedIds = [state.investments[0].id];
    }
    if (selectedIds.length > 1 && !metricManuallyChosen) {
      setActiveMetricBtn("pnl_pct");
    }
  }

  function renderBoxView() {
    boxGrid.innerHTML = "";
    if (state.investments.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      const t = document.createElement("div");
      t.className = "empty-state-title";
      t.textContent = "No investments recorded yet";
      const s = document.createElement("div");
      s.className = "empty-state-next";
      s.textContent = 'Click "+ Add Investment" to record a position.';
      empty.appendChild(t);
      empty.appendChild(s);
      boxGrid.appendChild(empty);
      return;
    }

    state.investments.forEach((inv) => {
      const card = document.createElement("article");
      card.className = "inv-card";
      const isSelected = selectedIds.includes(inv.id);
      const colorIdx = selectedIds.indexOf(inv.id);
      if (isSelected && colorIdx >= 0) {
        card.style.borderColor = COLORS[colorIdx % COLORS.length];
      }

      const top = document.createElement("div");
      top.className = "inv-card-top";

      const tickLabel = document.createElement("label");
      tickLabel.className = "inv-tick";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = isSelected;
      cb.addEventListener("change", () => {
        if (cb.checked) {
          if (selectedIds.length >= 5) {
            cb.checked = false;
            showAlert("You can compare at most 5 investments at once.");
            return;
          }
          clearAlert();
          selectedIds.push(inv.id);
          if (selectedIds.length > 1 && !metricManuallyChosen) {
            setActiveMetricBtn("pnl_pct");
          }
        } else {
          selectedIds = selectedIds.filter((x) => x !== inv.id);
        }
        renderBoxView();
        renderChart();
      });
      const titleSpan = document.createElement("span");
      titleSpan.className = "inv-card-title";
      titleSpan.textContent = `${inv.symbol} ${Number(inv.strike)} ${inv.option_type}`;
      tickLabel.appendChild(cb);
      tickLabel.appendChild(titleSpan);

      const badges = document.createElement("div");
      badges.className = "inv-card-badges";
      const sideBadge = document.createElement("span");
      sideBadge.className = `badge ${inv.side === "BUY" ? "badge-open" : "badge-closed"}`;
      sideBadge.textContent = inv.side;
      const statusBadge = document.createElement("span");
      statusBadge.className = `badge ${inv.status === "OPEN" ? "badge-open" : "badge-otm"}`;
      statusBadge.textContent = inv.status;
      badges.appendChild(sideBadge);
      badges.appendChild(statusBadge);

      top.appendChild(tickLabel);
      top.appendChild(badges);

      const pnlRow = document.createElement("div");
      pnlRow.className = "inv-card-pnl";
      const pnlVal = document.createElement("strong");
      const hasPnl = inv.current_pnl !== null && inv.current_pnl !== undefined;
      pnlVal.className = hasPnl ? (inv.current_pnl >= 0 ? "pos" : "neg") : "muted";
      pnlVal.textContent = hasPnl ? `${fmtPnlRs(inv.current_pnl)} (${fmtPct(inv.current_pnl_pct)})` : "No data";

      const daysEl = document.createElement("span");
      daysEl.className = "muted small-text";
      if (inv.status === "OPEN") {
        daysEl.textContent = inv.days_left !== null ? `${inv.days_left}d left` : "—";
      } else {
        daysEl.textContent = inv.status === "CLOSED" ? `Closed ${inv.exit_date || ""}` : "Expired";
      }
      pnlRow.appendChild(pnlVal);
      pnlRow.appendChild(daysEl);

      const meta = document.createElement("div");
      meta.className = "muted small-text inv-card-meta";
      meta.textContent = `Exp ${inv.expiry} | Entry ₹${fmtNum(inv.entry_price)} on ${inv.entry_date} | ${inv.lots} × ${inv.lot_size}`;

      card.appendChild(top);
      card.appendChild(pnlRow);
      card.appendChild(meta);

      if (inv.note) {
        const noteEl = document.createElement("div");
        noteEl.className = "muted small-text";
        noteEl.textContent = inv.note;
        card.appendChild(noteEl);
      }

      const actions = document.createElement("div");
      actions.className = "action-group";
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-secondary btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => openEditForm(inv));
      actions.appendChild(editBtn);

      const alertBtn = document.createElement("button");
      alertBtn.type = "button";
      alertBtn.className = "btn btn-secondary btn-sm";
      alertBtn.textContent = "Alert";
      alertBtn.addEventListener("click", () => openAlertForm("INVESTMENT", inv.id, invLabel(inv)));
      actions.appendChild(alertBtn);

      if (inv.status === "OPEN") {
        const closeBtn = document.createElement("button");
        closeBtn.type = "button";
        closeBtn.className = "btn btn-secondary btn-sm";
        closeBtn.textContent = "Close";
        closeBtn.addEventListener("click", () => openCloseForm(inv));
        actions.appendChild(closeBtn);
      }

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-danger btn-sm";
      delBtn.textContent = "Delete";
      delBtn.addEventListener("click", async () => {
        if (!window.confirm(`Delete ${invLabel(inv)} and all its daily history?`)) return;
        try {
          const resp = await fetch(`/api/investments/${inv.id}`, { method: "DELETE" });
          if (!resp.ok) throw new Error("Failed to delete investment.");
          state = await resp.json();
          syncSelectedDefaults();
          renderAll();
        } catch (err) {
          showAlert(err.message);
        }
      });
      actions.appendChild(delBtn);
      card.appendChild(actions);

      boxGrid.appendChild(card);
    });
  }

  function renderTableView() {
    tableBody.innerHTML = "";
    const invMap = new Map(state.investments.map((i) => [String(i.id), i]));
    const rows = [];
    for (const [invId, snaps] of Object.entries(state.snapshots || {})) {
      const inv = invMap.get(String(invId));
      if (!inv) continue;
      for (const s of snaps) {
        rows.push({ inv, snap: s });
      }
    }
    rows.sort((a, b) => (b.snap.date > a.snap.date ? 1 : b.snap.date < a.snap.date ? -1 : a.inv.id - b.inv.id));

    if (rows.length === 0) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "empty-cell";
      td.textContent = "No daily snapshots recorded yet.";
      tr.appendChild(td);
      tableBody.appendChild(tr);
      return;
    }

    for (const { inv, snap } of rows) {
      const tr = document.createElement("tr");
      const cDate = document.createElement("td");
      cDate.textContent = snap.date;

      const cInv = document.createElement("td");
      cInv.textContent = invLabel(inv);

      const cStock = document.createElement("td");
      cStock.className = "num";
      cStock.textContent = snap.stock_price !== null && snap.stock_price !== undefined ? `₹${fmtNum(snap.stock_price)}` : "No data";
      if (snap.stock_price === null || snap.stock_price === undefined) cStock.classList.add("muted");

      const cOpt = document.createElement("td");
      cOpt.className = "num";
      cOpt.textContent = snap.option_price !== null && snap.option_price !== undefined ? `₹${fmtNum(snap.option_price)}` : "No data";
      if (snap.option_price === null || snap.option_price === undefined) cOpt.classList.add("muted");

      const cPnl = document.createElement("td");
      cPnl.className = "num";
      cPnl.textContent = fmtPnlRs(snap.pnl);
      if (snap.pnl !== null && snap.pnl !== undefined) {
        cPnl.classList.add(snap.pnl >= 0 ? "pos" : "neg");
      } else {
        cPnl.classList.add("muted");
      }

      const cPct = document.createElement("td");
      cPct.className = "num";
      cPct.textContent = fmtPct(snap.pnl_pct);
      if (snap.pnl_pct !== null && snap.pnl_pct !== undefined) {
        cPct.classList.add(snap.pnl_pct >= 0 ? "pos" : "neg");
      } else {
        cPct.classList.add("muted");
      }

      tr.append(cDate, cInv, cStock, cOpt, cPnl, cPct);
      tableBody.appendChild(tr);
    }
  }

  function filterByRange(dates) {
    if (dates.length === 0 || currentRange === "ALL") return dates;
    const latest = new Date(dates[dates.length - 1] + "T00:00:00Z");
    const days = currentRange === "1W" ? 7 : 30;
    const cutoff = new Date(latest.getTime() - days * 86400000);
    return dates.filter((d) => new Date(d + "T00:00:00Z") >= cutoff);
  }

  function formatMetricValue(val) {
    if (val === null || val === undefined) return "No data";
    if (currentMetric === "pnl_pct") return fmtPct(val);
    if (currentMetric === "pnl") return fmtPnlRs(val);
    return `₹${fmtNum(val)}`;
  }

  function renderChart() {
    svgEl.innerHTML = "";
    legendEl.innerHTML = "";
    tooltipEl.classList.add("hidden");

    const invMap = new Map(state.investments.map((i) => [i.id, i]));
    const activeSeries = selectedIds
      .map((id, idx) => ({
        inv: invMap.get(id),
        color: COLORS[idx % COLORS.length],
        snaps: (state.snapshots && state.snapshots[String(id)]) || [],
      }))
      .filter((s) => s.inv);

    if (chartHint) {
      chartHint.textContent =
        activeSeries.length > 0
          ? `Comparing ${activeSeries.length} of 5 max`
          : "Tick 1–5 investments below to chart";
    }

    const allDatesSet = new Set();
    for (const s of activeSeries) {
      for (const row of s.snaps) allDatesSet.add(row.date);
    }
    const dates = filterByRange(Array.from(allDatesSet).sort());

    for (const s of activeSeries) {
      const item = document.createElement("span");
      item.className = "inv-legend-item";
      const dot = document.createElement("span");
      dot.className = "inv-legend-dot";
      dot.style.background = s.color;
      const lbl = document.createElement("span");
      lbl.textContent = invLabel(s.inv);
      item.append(dot, lbl);
      legendEl.appendChild(item);
    }

    const W = 800;
    const H = 260;
    const padL = 62;
    const padR = 18;
    const padT = 18;
    const padB = 34;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;

    if (activeSeries.length === 0 || dates.length === 0) {
      const txt = document.createElementNS("http://www.w3.org/2000/svg", "text");
      txt.setAttribute("x", String(W / 2));
      txt.setAttribute("y", String(H / 2));
      txt.setAttribute("text-anchor", "middle");
      txt.setAttribute("fill", "#94a3b8");
      txt.setAttribute("font-size", "14");
      txt.textContent = activeSeries.length === 0 ? "Select 1 to 5 investments to view chart" : "No snapshot data in selected range";
      svgEl.appendChild(txt);
      return;
    }

    const values = [];
    const seriesMaps = activeSeries.map((s) => {
      const m = new Map();
      for (const row of s.snaps) {
        const v = row[currentMetric];
        if (v !== null && v !== undefined) values.push(Number(v));
        m.set(row.date, v !== null && v !== undefined ? Number(v) : null);
      }
      return { ...s, byDate: m };
    });

    if (values.length === 0) {
      const txt = document.createElementNS("http://www.w3.org/2000/svg", "text");
      txt.setAttribute("x", String(W / 2));
      txt.setAttribute("y", String(H / 2));
      txt.setAttribute("text-anchor", "middle");
      txt.setAttribute("fill", "#94a3b8");
      txt.setAttribute("font-size", "14");
      txt.textContent = "No data available for this metric";
      svgEl.appendChild(txt);
      return;
    }

    let minV = Math.min(...values);
    let maxV = Math.max(...values);
    if (minV === maxV) {
      minV -= 1;
      maxV += 1;
    } else {
      const span = maxV - minV;
      minV -= span * 0.08;
      maxV += span * 0.08;
    }

    const xAt = (idx) => (dates.length === 1 ? padL + plotW / 2 : padL + (idx / (dates.length - 1)) * plotW);
    const yAt = (val) => padT + ((maxV - val) / (maxV - minV)) * plotH;

    // Grid lines + Y labels
    for (let i = 0; i <= 4; i += 1) {
      const v = minV + ((maxV - minV) * i) / 4;
      const y = yAt(v);
      const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
      line.setAttribute("x1", String(padL));
      line.setAttribute("x2", String(W - padR));
      line.setAttribute("y1", String(y));
      line.setAttribute("y2", String(y));
      line.setAttribute("stroke", "rgba(148, 163, 184, 0.14)");
      svgEl.appendChild(line);

      const lbl = document.createElementNS("http://www.w3.org/2000/svg", "text");
      lbl.setAttribute("x", String(padL - 8));
      lbl.setAttribute("y", String(y + 4));
      lbl.setAttribute("text-anchor", "end");
      lbl.setAttribute("fill", "#94a3b8");
      lbl.setAttribute("font-size", "11");
      lbl.textContent = currentMetric === "pnl_pct" ? `${fmtNum(v, 1)}%` : fmtNum(v, 0);
      svgEl.appendChild(lbl);
    }

    // X labels (up to 5 ticks so 390px stays readable)
    const tickCount = Math.min(5, dates.length);
    for (let t = 0; t < tickCount; t += 1) {
      const idx = tickCount === 1 ? 0 : Math.round((t / (tickCount - 1)) * (dates.length - 1));
      const x = xAt(idx);
      const lbl = document.createElementNS("http://www.w3.org/2000/svg", "text");
      lbl.setAttribute("x", String(x));
      lbl.setAttribute("y", String(H - 8));
      lbl.setAttribute("text-anchor", "middle");
      lbl.setAttribute("fill", "#94a3b8");
      lbl.setAttribute("font-size", "11");
      lbl.textContent = dates[idx].slice(5);
      svgEl.appendChild(lbl);
    }

    // Zero line if in range
    if (minV < 0 && maxV > 0) {
      const zy = yAt(0);
      const zline = document.createElementNS("http://www.w3.org/2000/svg", "line");
      zline.setAttribute("x1", String(padL));
      zline.setAttribute("x2", String(W - padR));
      zline.setAttribute("y1", String(zy));
      zline.setAttribute("y2", String(zy));
      zline.setAttribute("stroke", "rgba(148, 163, 184, 0.35)");
      zline.setAttribute("stroke-dasharray", "4 4");
      svgEl.appendChild(zline);
    }

    // Paths with gaps for null values
    for (const s of seriesMaps) {
      let dAttr = "";
      let inSeg = false;
      dates.forEach((d, idx) => {
        const val = s.byDate.get(d);
        if (val === null || val === undefined) {
          inSeg = false;
          return;
        }
        const x = xAt(idx).toFixed(1);
        const y = yAt(val).toFixed(1);
        dAttr += `${inSeg ? "L" : "M"}${x},${y} `;
        inSeg = true;
      });
      if (dAttr) {
        const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
        path.setAttribute("d", dAttr.trim());
        path.setAttribute("fill", "none");
        path.setAttribute("stroke", s.color);
        path.setAttribute("stroke-width", "2.2");
        path.setAttribute("stroke-linecap", "round");
        path.setAttribute("stroke-linejoin", "round");
        svgEl.appendChild(path);
      }

      dates.forEach((d, idx) => {
        const val = s.byDate.get(d);
        if (val === null || val === undefined) return;
        const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
        dot.setAttribute("cx", xAt(idx).toFixed(1));
        dot.setAttribute("cy", yAt(val).toFixed(1));
        dot.setAttribute("r", "3");
        dot.setAttribute("fill", s.color);
        svgEl.appendChild(dot);
      });
    }

    // Hover crosshair
    const hoverLine = document.createElementNS("http://www.w3.org/2000/svg", "line");
    hoverLine.setAttribute("y1", String(padT));
    hoverLine.setAttribute("y2", String(H - padB));
    hoverLine.setAttribute("stroke", "rgba(248, 250, 252, 0.35)");
    hoverLine.setAttribute("stroke-dasharray", "3 3");
    hoverLine.style.display = "none";
    svgEl.appendChild(hoverLine);

    const overlay = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    overlay.setAttribute("x", String(padL));
    overlay.setAttribute("y", String(padT));
    overlay.setAttribute("width", String(plotW));
    overlay.setAttribute("height", String(plotH));
    overlay.setAttribute("fill", "transparent");
    overlay.style.cursor = "crosshair";

    function handleMove(clientX) {
      const rect = svgEl.getBoundingClientRect();
      const relX = ((clientX - rect.left) / rect.width) * W;
      let nearestIdx = 0;
      let bestDist = Infinity;
      dates.forEach((_, idx) => {
        const dist = Math.abs(xAt(idx) - relX);
        if (dist < bestDist) {
          bestDist = dist;
          nearestIdx = idx;
        }
      });
      const d = dates[nearestIdx];
      const cx = xAt(nearestIdx);
      hoverLine.setAttribute("x1", String(cx));
      hoverLine.setAttribute("x2", String(cx));
      hoverLine.style.display = "";

      tooltipEl.innerHTML = "";
      const head = document.createElement("div");
      head.style.fontWeight = "600";
      head.textContent = d;
      tooltipEl.appendChild(head);
      for (const s of seriesMaps) {
        const rowEl = document.createElement("div");
        rowEl.style.color = s.color;
        rowEl.textContent = `${s.inv.symbol} ${Number(s.inv.strike)} ${s.inv.option_type}: ${formatMetricValue(s.byDate.get(d))}`;
        tooltipEl.appendChild(rowEl);
      }
      tooltipEl.classList.remove("hidden");
    }

    overlay.addEventListener("mousemove", (e) => handleMove(e.clientX));
    overlay.addEventListener("touchmove", (e) => {
      if (e.touches && e.touches[0]) handleMove(e.touches[0].clientX);
    }, { passive: true });
    overlay.addEventListener("mouseleave", () => {
      hoverLine.style.display = "none";
      tooltipEl.classList.add("hidden");
    });
    svgEl.appendChild(overlay);
  }

  function openAlertForm(kind, id, title) {
    if (!alertForm) return;
    form.classList.add("hidden");
    closeForm.classList.add("hidden");
    const rule = (alertState.rules || []).find((r) => r.item_kind === kind && r.item_id === id);
    alertItemKind.value = kind;
    alertItemId.value = String(id);
    alertFormTitle.textContent = `Alert Rule — ${title}`;
    alertLossPct.value = rule && rule.loss_pct !== null && rule.loss_pct !== undefined ? String(rule.loss_pct) : "20";
    alertPriceSource.value = rule ? rule.price_source : "OPTION";
    alertTargetPrice.value = rule && rule.target_price !== null && rule.target_price !== undefined ? String(rule.target_price) : "";
    alertStopLoss.value = rule && rule.stop_loss_price !== null && rule.stop_loss_price !== undefined ? String(rule.stop_loss_price) : "";
    alertExpiryDays.value = rule ? String(rule.expiry_days) : "3";
    alertEnabled.checked = rule ? Boolean(rule.enabled) : true;
    alertForm.classList.remove("hidden");
  }

  function renderAlertsList() {
    if (!alertsListEl) return;
    const events = alertState.events || [];
    if (events.length === 0) {
      alertsListEl.textContent = "No alerts triggered yet.";
      return;
    }
    alertsListEl.innerHTML = "";
    for (const ev of events.slice(0, 10)) {
      const row = document.createElement("div");
      row.style.padding = "6px 0";
      row.style.borderBottom = "1px solid var(--panel-border)";
      row.textContent = `[${ev.created_at || ""}] ${ev.message} (${ev.delivery_status})`;
      alertsListEl.appendChild(row);
    }
  }

  function renderAll() {
    renderAlertsList();
    if (activeMode === "watchlist") {
      renderWatchlistBoxView();
      renderWatchlistTableView();
      renderWatchlistChart();
      return;
    }
    renderBoxView();
    renderTableView();
    renderChart();
  }

  function wlLabel(it) {
    return it.item_type === "STOCK"
      ? `${it.symbol} (EQ)`
      : `${it.symbol} ${Number(it.strike)} ${it.option_type}`;
  }

  function renderWatchlistSelectors() {
    if (!wlListSelect || !wlFormList) return;
    const curFilter = wlListSelect.value || "ALL";
    wlListSelect.innerHTML = "";
    const allOpt = document.createElement("option");
    allOpt.value = "ALL";
    allOpt.textContent = "All Lists";
    wlListSelect.appendChild(allOpt);

    wlFormList.innerHTML = "";
    for (const wl of wlState.watchlists || []) {
      const o1 = document.createElement("option");
      o1.value = String(wl.id);
      o1.textContent = wl.name;
      if (String(wl.id) === curFilter) o1.selected = true;
      wlListSelect.appendChild(o1);

      const o2 = document.createElement("option");
      o2.value = String(wl.id);
      o2.textContent = wl.name;
      wlFormList.appendChild(o2);
    }
  }

  function filteredWatchlistItems() {
    const filterId = wlListSelect ? wlListSelect.value : "ALL";
    const items = wlState.items || [];
    if (!filterId || filterId === "ALL") return items;
    return items.filter((it) => String(it.watchlist_id) === filterId);
  }

  function renderWatchlistBoxView() {
    boxGrid.innerHTML = "";
    const items = filteredWatchlistItems();
    if (items.length === 0) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      const t = document.createElement("div");
      t.className = "empty-state-title";
      t.textContent = "No watchlist items yet";
      const s = document.createElement("div");
      s.className = "empty-state-next";
      s.textContent = 'Star rows on /stocks or click "+ Add Watch" above.';
      empty.append(t, s);
      boxGrid.appendChild(empty);
      return;
    }

    items.forEach((it) => {
      const card = document.createElement("article");
      card.className = "inv-card";
      const isSel = wlSelectedIds.includes(it.id);
      const colorIdx = wlSelectedIds.indexOf(it.id);
      if (isSel && colorIdx >= 0) card.style.borderColor = COLORS[colorIdx % COLORS.length];

      const top = document.createElement("div");
      top.className = "inv-card-top";
      const tickLabel = document.createElement("label");
      tickLabel.className = "inv-tick";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = isSel;
      cb.addEventListener("change", () => {
        if (cb.checked) {
          if (wlSelectedIds.length >= 5) {
            cb.checked = false;
            showAlert("You can compare at most 5 items at once.");
            return;
          }
          clearAlert();
          wlSelectedIds.push(it.id);
        } else {
          wlSelectedIds = wlSelectedIds.filter((x) => x !== it.id);
        }
        renderWatchlistBoxView();
        renderWatchlistChart();
      });
      const titleSpan = document.createElement("span");
      titleSpan.className = "inv-card-title";
      titleSpan.textContent = wlLabel(it);
      tickLabel.append(cb, titleSpan);

      const badges = document.createElement("div");
      badges.className = "inv-card-badges";
      const listBadge = document.createElement("span");
      listBadge.className = "badge badge-otm";
      listBadge.textContent = it.watchlist_name || "Default";
      const stBadge = document.createElement("span");
      stBadge.className = `badge ${it.status === "ACTIVE" ? "badge-open" : "badge-otm"}`;
      stBadge.textContent = it.status;
      badges.append(listBadge, stBadge);
      top.append(tickLabel, badges);

      const pxRow = document.createElement("div");
      pxRow.className = "inv-card-pnl";
      const pxVal = document.createElement("strong");
      const mainPx = it.item_type === "STOCK" ? it.current_stock_price : it.current_price;
      pxVal.textContent = mainPx !== null && mainPx !== undefined ? `₹${fmtNum(mainPx)}` : "No data";
      const chgEl = document.createElement("span");
      chgEl.className = it.day_change_pct !== null && it.day_change_pct !== undefined
        ? (it.day_change_pct >= 0 ? "pos small-text" : "neg small-text")
        : "muted small-text";
      chgEl.textContent = it.day_change_pct !== null && it.day_change_pct !== undefined
        ? `Day ${fmtPct(it.day_change_pct)}`
        : "Day —";
      pxRow.append(pxVal, chgEl);

      const meta = document.createElement("div");
      meta.className = "muted small-text";
      meta.textContent = it.item_type === "STOCK"
        ? `Added ${it.added_date}`
        : `Exp ${it.expiry} | Added ${it.added_date}`;

      card.append(top, pxRow, meta);
      if (it.note) {
        const noteEl = document.createElement("div");
        noteEl.className = "muted small-text";
        noteEl.textContent = it.note;
        card.appendChild(noteEl);
      }

      const actions = document.createElement("div");
      actions.className = "action-group";
      const alertBtn = document.createElement("button");
      alertBtn.type = "button";
      alertBtn.className = "btn btn-secondary btn-sm";
      alertBtn.textContent = "Alert";
      alertBtn.addEventListener("click", () => openAlertForm("WATCHLIST", it.id, wlLabel(it)));
      actions.appendChild(alertBtn);

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-danger btn-sm";
      delBtn.textContent = "Remove";
      delBtn.addEventListener("click", async () => {
        if (!window.confirm(`Remove ${wlLabel(it)} from watchlist?`)) return;
        const resp = await fetch(`/api/watchlist/items/${it.id}`, { method: "DELETE" });
        if (resp.ok) {
          wlState = await resp.json();
          wlSelectedIds = wlSelectedIds.filter((x) => x !== it.id);
          renderWatchlistSelectors();
          renderAll();
        }
      });
      actions.appendChild(delBtn);
      card.appendChild(actions);
      boxGrid.appendChild(card);
    });
  }

  function renderWatchlistTableView() {
    tableBody.innerHTML = "";
    const itemMap = new Map((wlState.items || []).map((i) => [String(i.id), i]));
    const rows = [];
    for (const [id, snaps] of Object.entries(wlState.snapshots || {})) {
      const it = itemMap.get(String(id));
      if (!it) continue;
      for (const s of snaps) rows.push({ it, snap: s });
    }
    rows.sort((a, b) => (b.snap.date > a.snap.date ? 1 : -1));
    if (rows.length === 0) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "empty-cell";
      td.textContent = "No watchlist snapshots recorded yet.";
      tr.appendChild(td);
      tableBody.appendChild(tr);
      return;
    }
    for (const { it, snap } of rows) {
      const tr = document.createElement("tr");
      const c1 = document.createElement("td"); c1.textContent = snap.date;
      const c2 = document.createElement("td"); c2.textContent = wlLabel(it);
      const c3 = document.createElement("td"); c3.className = "num"; c3.textContent = snap.stock_price !== null && snap.stock_price !== undefined ? `₹${fmtNum(snap.stock_price)}` : "No data";
      const c4 = document.createElement("td"); c4.className = "num"; c4.textContent = snap.option_price !== null && snap.option_price !== undefined ? `₹${fmtNum(snap.option_price)}` : "No data";
      const c5 = document.createElement("td"); c5.className = "num muted"; c5.textContent = "—";
      const c6 = document.createElement("td"); c6.className = "num muted"; c6.textContent = "—";
      tr.append(c1, c2, c3, c4, c5, c6);
      tableBody.appendChild(tr);
    }
  }

  function renderWatchlistChart() {
    svgEl.innerHTML = "";
    legendEl.innerHTML = "";
    tooltipEl.classList.add("hidden");

    const itemMap = new Map((wlState.items || []).map((i) => [i.id, i]));
    const activeSeries = wlSelectedIds
      .map((id, idx) => ({
        inv: itemMap.get(id),
        color: COLORS[idx % COLORS.length],
        snaps: (wlState.snapshots && wlState.snapshots[String(id)]) || [],
      }))
      .filter((s) => s.inv);

    if (chartHint) {
      chartHint.textContent = activeSeries.length > 0 ? `Comparing ${activeSeries.length} of 5 max` : "Tick 1–5 watchlist items to chart";
    }
    const metricKey = currentMetric === "stock_price" ? "stock_price" : "option_price";
    const allDatesSet = new Set();
    for (const s of activeSeries) for (const r of s.snaps) allDatesSet.add(r.date);
    const dates = filterByRange(Array.from(allDatesSet).sort());

    for (const s of activeSeries) {
      const item = document.createElement("span");
      item.className = "inv-legend-item";
      const dot = document.createElement("span");
      dot.className = "inv-legend-dot";
      dot.style.background = s.color;
      const lbl = document.createElement("span");
      lbl.textContent = wlLabel(s.inv);
      item.append(dot, lbl);
      legendEl.appendChild(item);
    }

    const W = 800, H = 260, padL = 62, padR = 18, padT = 18, padB = 34;
    const plotW = W - padL - padR, plotH = H - padT - padB;
    const values = [];
    const seriesMaps = activeSeries.map((s) => {
      const m = new Map();
      for (const r of s.snaps) {
        const v = s.inv.item_type === "STOCK" ? r.stock_price : r[metricKey];
        if (v !== null && v !== undefined) values.push(Number(v));
        m.set(r.date, v !== null && v !== undefined ? Number(v) : null);
      }
      return { ...s, byDate: m };
    });

    if (activeSeries.length === 0 || dates.length === 0 || values.length === 0) {
      const txt = document.createElementNS("http://www.w3.org/2000/svg", "text");
      txt.setAttribute("x", String(W / 2));
      txt.setAttribute("y", String(H / 2));
      txt.setAttribute("text-anchor", "middle");
      txt.setAttribute("fill", "#94a3b8");
      txt.setAttribute("font-size", "14");
      txt.textContent = activeSeries.length === 0 ? "Select 1 to 5 watchlist items to view chart" : "No watchlist snapshot data yet";
      svgEl.appendChild(txt);
      return;
    }

    let minV = Math.min(...values), maxV = Math.max(...values);
    if (minV === maxV) { minV -= 1; maxV += 1; } else { const sp = maxV - minV; minV -= sp * 0.08; maxV += sp * 0.08; }
    const xAt = (idx) => (dates.length === 1 ? padL + plotW / 2 : padL + (idx / (dates.length - 1)) * plotW);
    const yAt = (val) => padT + ((maxV - val) / (maxV - minV)) * plotH;

    for (const s of seriesMaps) {
      let dAttr = "", inSeg = false;
      dates.forEach((d, idx) => {
        const val = s.byDate.get(d);
        if (val === null || val === undefined) { inSeg = false; return; }
        dAttr += `${inSeg ? "L" : "M"}${xAt(idx).toFixed(1)},${yAt(val).toFixed(1)} `;
        inSeg = true;
      });
      if (dAttr) {
        const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
        path.setAttribute("d", dAttr.trim());
        path.setAttribute("fill", "none");
        path.setAttribute("stroke", s.color);
        path.setAttribute("stroke-width", "2.2");
        svgEl.appendChild(path);
      }
    }
  }

  async function loadInvestments() {
    try {
      const [invResp, wlResp, alResp] = await Promise.all([
        fetch("/api/investments"),
        fetch("/api/watchlist"),
        fetch("/api/alerts"),
      ]);
      if (!invResp.ok) throw new Error("Failed to load investments.");
      state = await invResp.json();
      if (wlResp.ok) {
        wlState = await wlResp.json();
        if (wlSelectedIds.length === 0 && (wlState.items || []).length > 0) {
          wlSelectedIds = [wlState.items[0].id];
        }
        renderWatchlistSelectors();
      }
      if (alResp.ok) {
        alertState = await alResp.json();
      }
      syncSelectedDefaults();
      renderAll();
    } catch (err) {
      showAlert(err.message);
    }
  }

  if (modeToggle) {
    modeToggle.addEventListener("click", (e) => {
      const btn = e.target.closest(".toggle-btn");
      if (!btn) return;
      activeMode = btn.dataset.mode;
      for (const b of modeToggle.querySelectorAll(".toggle-btn")) {
        b.classList.toggle("active", b === btn);
      }
      const isWl = activeMode === "watchlist";
      if (wlToolbar) wlToolbar.classList.toggle("hidden", !isWl);
      if (addToggleBtn) addToggleBtn.classList.toggle("hidden", isWl);
      if (wlAddToggleBtn) wlAddToggleBtn.classList.toggle("hidden", !isWl);
      form.classList.add("hidden");
      closeForm.classList.add("hidden");
      renderAll();
    });
  }

  if (wlAddToggleBtn && wlForm) {
    wlAddToggleBtn.addEventListener("click", () => wlForm.classList.toggle("hidden"));
  }
  if (wlCancelBtn && wlForm) {
    wlCancelBtn.addEventListener("click", () => wlForm.classList.add("hidden"));
  }
  if (wlListSelect) {
    wlListSelect.addEventListener("change", () => renderAll());
  }
  if (wlItemType) {
    wlItemType.addEventListener("change", () => {
      const isStock = wlItemType.value === "STOCK";
      for (const el of document.querySelectorAll(".wl-contract-only")) {
        el.classList.toggle("hidden", isStock);
      }
    });
  }
  if (wlCreateListBtn) {
    wlCreateListBtn.addEventListener("click", async () => {
      const name = (wlNewListInput.value || "").trim();
      if (!name) return;
      const resp = await fetch("/api/watchlist/lists", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      if (resp.ok) {
        wlState = await resp.json();
        wlNewListInput.value = "";
        renderWatchlistSelectors();
        renderAll();
      }
    });
  }
  if (wlForm) {
    wlForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAlert();
      const itype = wlItemType.value;
      const resp = await fetch("/api/watchlist/items", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          watchlist_id: Number(wlFormList.value),
          item_type: itype,
          symbol: wlSymbol.value.trim().toUpperCase(),
          expiry: itype === "STOCK" ? "" : wlExpiry.value,
          strike: itype === "STOCK" ? 0 : Number(wlStrike.value || 0),
          option_type: itype === "STOCK" ? "" : wlOptionType.value,
          note: wlNote.value.trim() || null,
        }),
      });
      if (resp.ok) {
        wlState = await resp.json();
        wlForm.classList.add("hidden");
        if (wlSelectedIds.length === 0 && (wlState.items || []).length > 0) {
          wlSelectedIds = [wlState.items[0].id];
        }
        renderWatchlistSelectors();
        renderAll();
      } else {
        showAlert("Failed to add watchlist item.");
      }
    });
  }

  if (alertCancelBtn && alertForm) {
    alertCancelBtn.addEventListener("click", () => alertForm.classList.add("hidden"));
  }
  if (alertForm) {
    alertForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      clearAlert();
      const kind = alertItemKind.value;
      const id = alertItemId.value;
      const resp = await fetch(`/api/alerts/${kind}/${id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          enabled: alertEnabled.checked,
          loss_pct: alertLossPct.value !== "" ? Number(alertLossPct.value) : null,
          price_source: alertPriceSource.value,
          target_price: alertTargetPrice.value !== "" ? Number(alertTargetPrice.value) : null,
          stop_loss_price: alertStopLoss.value !== "" ? Number(alertStopLoss.value) : null,
          expiry_days: Number(alertExpiryDays.value || 0),
        }),
      });
      if (resp.ok) {
        alertState = await resp.json();
        alertForm.classList.add("hidden");
        renderAlertsList();
      } else {
        showAlert("Failed to save alert rule.");
      }
    });
  }

  viewToggle.addEventListener("click", (e) => {
    const btn = e.target.closest(".toggle-btn");
    if (!btn) return;
    currentView = btn.dataset.view;
    for (const b of viewToggle.querySelectorAll(".toggle-btn")) {
      b.classList.toggle("active", b === btn);
    }
    boxSection.classList.toggle("hidden", currentView !== "box");
    tableSection.classList.toggle("hidden", currentView !== "table");
  });

  metricToggle.addEventListener("click", (e) => {
    const btn = e.target.closest(".toggle-btn");
    if (!btn) return;
    metricManuallyChosen = true;
    setActiveMetricBtn(btn.dataset.metric);
    renderChart();
  });

  rangeToggle.addEventListener("click", (e) => {
    const btn = e.target.closest(".toggle-btn");
    if (!btn) return;
    currentRange = btn.dataset.range;
    for (const b of rangeToggle.querySelectorAll(".toggle-btn")) {
      b.classList.toggle("active", b === btn);
    }
    renderChart();
  });

  addToggleBtn.addEventListener("click", () => {
    if (form.classList.contains("hidden")) {
      openAddForm();
    } else {
      form.classList.add("hidden");
    }
  });

  cancelBtn.addEventListener("click", () => form.classList.add("hidden"));
  closeCancelBtn.addEventListener("click", () => closeForm.classList.add("hidden"));

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAlert();
    const editId = editIdInput.value.trim();
    const payload = {
      symbol: symbolInput.value.trim().toUpperCase(),
      expiry: expiryInput.value,
      strike: Number(strikeInput.value),
      option_type: optionTypeInput.value,
      side: sideInput.value,
      entry_date: entryDateInput.value,
      entry_price: Number(entryPriceInput.value),
      lots: Number(lotsInput.value),
      lot_size: Number(lotSizeInput.value),
      margin: marginInput.value !== "" ? Number(marginInput.value) : null,
      note: noteInput.value.trim() || null,
    };
    try {
      const url = editId ? `/api/investments/${editId}` : "/api/investments";
      const method = editId ? "PUT" : "POST";
      const resp = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || "Failed to save investment.");
      }
      state = await resp.json();
      form.classList.add("hidden");
      syncSelectedDefaults();
      renderAll();
    } catch (err) {
      showAlert(err.message);
    }
  });

  closeForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAlert();
    const closeId = closeIdInput.value.trim();
    try {
      const resp = await fetch(`/api/investments/${closeId}/close`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          exit_date: exitDateInput.value,
          exit_price: Number(exitPriceInput.value),
        }),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || "Failed to close investment.");
      }
      state = await resp.json();
      closeForm.classList.add("hidden");
      renderAll();
    } catch (err) {
      showAlert(err.message);
    }
  });

  syncBtn.addEventListener("click", async () => {
    clearAlert();
    syncBtn.classList.add("btn-busy");
    try {
      const resp = await fetch("/api/investments/sync", { method: "POST" });
      if (!resp.ok) throw new Error("Sync failed.");
      state = await resp.json();
      renderAll();
    } catch (err) {
      showAlert(err.message);
    } finally {
      syncBtn.classList.remove("btn-busy");
    }
  });

  loadInvestments();
})();
