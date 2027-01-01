(() => {
  const REFRESH_STORAGE_KEY = "stocks_refresh_interval_v2";
  const FILTERS_STORAGE_KEY = "stocks_filters_v1";

  const searchInput = document.getElementById("stock-search-input");
  const stockSelect = document.getElementById("stock-select");
  const expirySelect = document.getElementById("stock-expiry-select");
  const dataDateSelect = document.getElementById("stock-data-date-select");
  const dataDateBanner = document.getElementById("stock-data-date-banner");
  const spotInput = document.getElementById("stock-spot-input");
  const spotHint = document.getElementById("stock-spot-hint");
  const resetSpotLink = document.getElementById("stock-reset-spot");
  const targetInput = document.getElementById("stock-target-input");
  const targetHint = document.getElementById("stock-target-hint");
  const resetTargetLink = document.getElementById("stock-reset-target");
  const defaultMoveInput = document.getElementById("stock-default-move");
  const indexMoveInput = document.getElementById("stock-index-move");
  const msBtn = document.getElementById("stock-ms-btn");
  const msPanel = document.getElementById("stock-ms-panel");
  const msSearch = document.getElementById("stock-ms-search");
  const msSelectAll = document.getElementById("stock-ms-select-all");
  const msClear = document.getElementById("stock-ms-clear");
  const msList = document.getElementById("stock-ms-list");
  const INDEX_SET = new Set(["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"]);
  const targetModeSelect = document.getElementById("stock-target-mode");
  const extraMoveInput = document.getElementById("stock-extra-move");
  const moveSourceSelect = document.getElementById("stock-move-source");
  const moveHistOpt = document.getElementById("stock-move-hist-opt");
  const maxStrikeInput = document.getElementById("stock-max-strike");
  const maxCostInput = document.getElementById("stock-max-cost");
  const minLtpInput = document.getElementById("stock-min-ltp");
  const minOiInput = document.getElementById("stock-min-oi");
  const staleMinInput = document.getElementById("stock-stale-min");
  const beMinInput = document.getElementById("stock-be-min");
  const beMaxInput = document.getElementById("stock-be-max");
  const beMaxWrap = document.getElementById("stock-be-max-wrap");
  const roiMinInput = document.getElementById("stock-roi-min");
  const refreshSelect = document.getElementById("stock-refresh-select");
  const sortSelect = document.getElementById("stock-sort-select");
  const sellScenarioSelect = document.getElementById("stock-sell-scenario-select");
  const sellScenarioNote = document.getElementById("stock-sell-scenario-note");
  const thRoi = document.getElementById("stock-th-roi");
  const thMargin = document.getElementById("stock-th-margin");
  const sortableHeaders = document.querySelectorAll("th[data-sort-col]");
  let currentSort = sortSelect ? sortSelect.value : "classification";

  const HEADER_LABELS = {
    be_pct: "BE %",
    net_roi_pct: "Net ROI %",
    net_profit: "Net Profit (₹)",
  };

  function setSortValue(nextSort) {
    currentSort = nextSort || "classification";
    if (!sortSelect) return;
    const hasOpt = Array.from(sortSelect.options).some((o) => o.value === currentSort);
    if (!hasOpt) {
      const opt = document.createElement("option");
      opt.value = currentSort;
      opt.textContent = currentSort.replace(/_/g, " ").toUpperCase();
      sortSelect.appendChild(opt);
    }
    sortSelect.value = currentSort;
  }

  function renderSortArrows() {
    sortableHeaders.forEach((th) => {
      const col = th.dataset.sortCol;
      let base = HEADER_LABELS[col];
      if (col === "roi_pct") base = selectedSide === "SELL" ? "ROI % (on margin)" : "ROI % @ target";
      if (col === "margin") base = selectedSide === "SELL" ? "Margin (blocked)" : "Cost (premium x lot)";
      const isAsc = currentSort === `${col}_asc` || (col === "margin" && currentSort === "margin");
      const isDesc =
        currentSort === `${col}_desc` ||
        (col !== "margin" && currentSort === col);
      th.classList.toggle("sort-active", isAsc || isDesc);
      if (isAsc) {
        th.textContent = `${base} ▲`;
      } else if (isDesc) {
        th.textContent = `${base} ▼`;
      } else {
        th.textContent = base;
      }
    });
  }

  const applyBtn = document.getElementById("stock-apply-btn");
  const includePartialCheckbox = document.getElementById("stock-include-partial");
  const estChargesCheckbox = document.getElementById("stock-est-charges");
  const showAllBtn = document.getElementById("stock-show-all-btn");
  const toggleEntryBtn = document.getElementById("stock-toggle-entry-btn");
  const reloginLink = document.getElementById("stock-relogin-link");
  const entryPanel = document.getElementById("stock-entry-panel");
  const tbody = document.getElementById("stock-tbody");
  const alertBanner = document.getElementById("alert-banner");
  const marketBadge = document.getElementById("market-badge");

  const statusLine = document.getElementById("stock-status-line");
  const instrumentsDateEl = document.getElementById("stock-instruments-date");
  const throttledBadge = document.getElementById("stock-throttled-badge");
  const delayedBadge = document.getElementById("stock-delayed-badge");
  const shortlistLine = document.getElementById("stock-shortlist-line");
  const staleHiddenNote = document.getElementById("stock-stale-hidden-note");
  const spotNote = document.getElementById("stock-spot-note");
  const pollerFooter = document.getElementById("stock-poller-footer");
  const closedNote = document.getElementById("stock-closed-note");
  const incompleteNote = document.getElementById("stock-incomplete-note");
  const classSummary = document.getElementById("stock-class-summary");

  const pageSizeSelect = document.getElementById("stock-page-size");
  const prevBtn = document.getElementById("stock-prev-btn");
  const nextBtn = document.getElementById("stock-next-btn");
  const pageInfo = document.getElementById("stock-page-info");

  const typeButtons = document.querySelectorAll("#stock-type-toggle .toggle-btn");
  const sideButtons = document.querySelectorAll("#stock-side-toggle .toggle-btn");
  const classChips = document.querySelectorAll("#stock-class-chips .chip");

  const manualForm = document.getElementById("stock-manual-form");
  const manualSubmitBtn = document.getElementById("stock-manual-submit-btn");
  const csvForm = document.getElementById("stock-csv-form");
  const csvSubmitBtn = document.getElementById("stock-csv-submit-btn");
  const csvFileInput = document.getElementById("stock-csv-file");
  const csvTextarea = document.getElementById("stock-csv-textarea");
  const sampleBtn = document.getElementById("stock-sample-btn");
  const clearBtn = document.getElementById("stock-clear-btn");

  let selectedType = "ALL";
  let selectedSide = "BUY";
  let selectedClass = "QUALIFIED";
  let currentPage = 1;
  let ws = null;
  let wsReconnectTimer = null;
  let debounceTimer = null;
  let lastSymbolsKey = "";
  let lastExpiriesKey = "";
  let lastDataDatesKey = "";
  let lastVisibleSentKey = "";
  let histPollTimer = null;
  let starredKeys = new Set();
  let selectedSymbolsSet = new Set();
  let allAvailableSymbols = [];
  let savedSymbolPending = null;
  let savedExpiryPending = null;
  let savedDataDatePending = null;

  function saveFilters() {
    try {
      const payload = {
        selectedType,
        selectedSide,
        selectedClass,
        symbol: selectedSymbolsSet.size > 0 ? Array.from(selectedSymbolsSet).join(",") : "ALL",
        expiry: expirySelect ? expirySelect.value : "",
        dataDate: dataDateSelect ? dataDateSelect.value : "live",
        beMin: beMinInput ? beMinInput.value : "",
        beMax: beMaxInput ? beMaxInput.value : "",
        roiMin: roiMinInput ? roiMinInput.value : "",
        pageSize: pageSizeSelect ? pageSizeSelect.value : "50",
        sort: currentSort || (sortSelect ? sortSelect.value : "classification"),
        search: searchInput ? searchInput.value : "",
        maxCost: maxCostInput ? maxCostInput.value : "",
        minLtp: minLtpInput ? minLtpInput.value : "",
        minOi: minOiInput ? minOiInput.value : "",
        staleMin: staleMinInput ? staleMinInput.value : "",
        defaultMove: defaultMoveInput ? defaultMoveInput.value : "",
        indexMove: indexMoveInput ? indexMoveInput.value : "",
      };
      localStorage.setItem(FILTERS_STORAGE_KEY, JSON.stringify(payload));
    } catch {
      // Ignore storage errors
    }
  }

  function restoreFilters() {
    try {
      const raw = localStorage.getItem(FILTERS_STORAGE_KEY);
      if (!raw) return;
      const saved = JSON.parse(raw);
      if (!saved || typeof saved !== "object") return;

      if (saved.selectedType && ["ALL", "CE", "PE"].includes(saved.selectedType)) {
        selectedType = saved.selectedType;
        typeButtons.forEach((b) => b.classList.toggle("active", b.dataset.type === selectedType));
      }
      if (saved.selectedSide && ["BUY", "SELL"].includes(saved.selectedSide)) {
        selectedSide = saved.selectedSide;
        sideButtons.forEach((b) => b.classList.toggle("active", b.dataset.side === selectedSide));
      }
      if (saved.selectedClass) {
        selectedClass = saved.selectedClass;
        classChips.forEach((c) => c.classList.toggle("active", c.dataset.class === selectedClass));
        if (includePartialCheckbox && (selectedClass === "QUALIFIED" || selectedClass === "QUALIFIED,PARTIAL")) {
          includePartialCheckbox.checked = selectedClass === "QUALIFIED,PARTIAL";
        }
      }
      if (beMinInput && saved.beMin !== undefined && saved.beMin !== "") beMinInput.value = saved.beMin;
      if (beMaxInput && saved.beMax !== undefined) beMaxInput.value = saved.beMax;
      if (roiMinInput && saved.roiMin !== undefined && saved.roiMin !== "") roiMinInput.value = saved.roiMin;
      if (pageSizeSelect && saved.pageSize) pageSizeSelect.value = saved.pageSize;
      if (saved.sort) setSortValue(saved.sort);
      if (searchInput && saved.search !== undefined) searchInput.value = saved.search;
      if (maxCostInput && saved.maxCost !== undefined) maxCostInput.value = saved.maxCost;
      if (minLtpInput && saved.minLtp !== undefined && saved.minLtp !== "") minLtpInput.value = saved.minLtp;
      if (minOiInput && saved.minOi !== undefined && saved.minOi !== "") minOiInput.value = saved.minOi;
      if (staleMinInput && saved.staleMin !== undefined && saved.staleMin !== "") staleMinInput.value = saved.staleMin;
      if (defaultMoveInput && saved.defaultMove !== undefined && saved.defaultMove !== "") defaultMoveInput.value = saved.defaultMove;
      if (indexMoveInput && saved.indexMove !== undefined && saved.indexMove !== "") indexMoveInput.value = saved.indexMove;

      if (saved.symbol && saved.symbol !== "ALL") {
        savedSymbolPending = saved.symbol;
        selectedSymbolsSet = new Set(
          String(saved.symbol)
            .split(",")
            .map((s) => s.trim().toUpperCase())
            .filter(Boolean)
        );
      }
      if (saved.expiry) savedExpiryPending = saved.expiry;
      if (saved.dataDate) savedDataDatePending = saved.dataDate;
    } catch {
      // Ignore malformed storage
    }
  }

  const savedRefresh = localStorage.getItem(REFRESH_STORAGE_KEY);
  if (savedRefresh && ["1", "2", "5", "10", "15", "20", "30", "45", "60"].includes(savedRefresh)) {
    refreshSelect.value = savedRefresh;
  } else {
    refreshSelect.value = "15";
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

  async function withBusy(btn, busyLabel, fn) {
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = busyLabel;
    try {
      await fn();
    } finally {
      btn.disabled = false;
      btn.textContent = orig;
    }
  }

  function syncStockLockState() {
    const singleStock = Boolean(stockSelect.value && stockSelect.value !== "ALL");
    spotInput.disabled = !singleStock;
    targetInput.disabled = !singleStock;
    if (!singleStock) {
      spotInput.value = "";
      targetInput.value = "";
      spotInput.title = "Select one stock to use this";
      targetInput.title = "select one stock";
      spotInput.placeholder = "Select one stock to use this";
      targetInput.placeholder = "select one stock";
      spotHint.textContent = "Select one stock to use this";
      targetHint.textContent = "select one stock";
    } else {
      spotInput.title = "Override spot price for selected stock";
      targetInput.title = "Optional target price for selected stock";
      spotInput.placeholder = "Use saved spot";
      targetInput.placeholder = "Optional target";
      spotHint.textContent = "Applies to selected stock only";
      targetHint.textContent = "Optional. Blank = use Default move % (CE up, PE down)";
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

  function fmtRowTimeIST(isoString) {
    if (!isoString) return "No data";
    const dt = new Date(isoString);
    if (Number.isNaN(dt.getTime())) return "No data";
    return (
      new Intl.DateTimeFormat("en-IN", {
        timeZone: "Asia/Kolkata",
        day: "2-digit",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
        hour12: true,
      }).format(dt) + " IST"
    );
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

  function syncMultiSelectButton() {
    if (!msBtn) return;
    if (selectedSymbolsSet.size === 0) {
      msBtn.textContent = "All Stocks & Indices";
    } else if (selectedSymbolsSet.size === 1) {
      msBtn.textContent = Array.from(selectedSymbolsSet)[0];
    } else {
      msBtn.textContent = `${selectedSymbolsSet.size} selected`;
    }
    if (stockSelect) {
      stockSelect.value = selectedSymbolsSet.size === 1 ? Array.from(selectedSymbolsSet)[0] : "ALL";
    }
  }

  function renderMultiSelectList() {
    if (!msList) return;
    const q = (msSearch ? msSearch.value : "").trim().toUpperCase();
    msList.textContent = "";
    const filtered = q ? allAvailableSymbols.filter((s) => s.includes(q)) : allAvailableSymbols;
    const indices = filtered.filter((s) => INDEX_SET.has(s));
    const stocks = filtered.filter((s) => !INDEX_SET.has(s));

    const appendGroup = (label, items) => {
      if (!items.length) return;
      const hdr = document.createElement("div");
      hdr.className = "ms-group-label";
      hdr.textContent = label;
      msList.appendChild(hdr);
      for (const sym of items) {
        const row = document.createElement("label");
        row.className = "ms-item";
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.value = sym;
        cb.checked = selectedSymbolsSet.has(sym);
        cb.addEventListener("change", () => {
          if (cb.checked) selectedSymbolsSet.add(sym);
          else selectedSymbolsSet.delete(sym);
          syncMultiSelectButton();
          syncStockLockState();
          currentPage = 1;
          applyAndReconnect();
        });
        const span = document.createElement("span");
        span.textContent = sym;
        row.appendChild(cb);
        row.appendChild(span);
        msList.appendChild(row);
      }
    };

    appendGroup("Indices", indices);
    appendGroup("Stocks", stocks);
    if (!indices.length && !stocks.length) {
      const empty = document.createElement("div");
      empty.className = "muted small-text";
      empty.style.padding = "0.4rem";
      empty.textContent = "No match";
      msList.appendChild(empty);
    }
  }

  function buildQuery(includeInterval = false) {
    const params = new URLSearchParams();
    if (selectedSymbolsSet.size > 0) {
      params.set("symbol", Array.from(selectedSymbolsSet).join(","));
      if (selectedSymbolsSet.size === 1) {
        if (spotInput.value !== "") params.set("spot_price", spotInput.value);
        if (targetInput.value !== "") params.set("target_price", targetInput.value);
      }
    }
    if (searchInput.value.trim()) params.set("search", searchInput.value.trim());
    if (expirySelect.value) params.set("expiry", expirySelect.value);
    if (dataDateSelect && dataDateSelect.value && dataDateSelect.value !== "live") {
      params.set("data_date", dataDateSelect.value);
    }
    if (defaultMoveInput.value !== "") params.set("default_move_pct", defaultMoveInput.value);
    if (indexMoveInput && indexMoveInput.value !== "") params.set("index_default_move_pct", indexMoveInput.value);
    if (targetModeSelect) params.set("target_mode", targetModeSelect.value || "fixed");
    if (extraMoveInput && extraMoveInput.value !== "") params.set("extra_move_pct", extraMoveInput.value);
    if (moveSourceSelect) params.set("move_source", moveSourceSelect.value || "fixed");
    if (maxStrikeInput.value) params.set("max_strike", maxStrikeInput.value);
    if (maxCostInput.value) params.set("max_cost", maxCostInput.value);
    if (minLtpInput && minLtpInput.value !== "") params.set("min_ltp", minLtpInput.value);
    if (minOiInput && minOiInput.value !== "") params.set("min_oi", minOiInput.value);
    if (staleMinInput && staleMinInput.value !== "") params.set("stale_minutes", staleMinInput.value);
    if (estChargesCheckbox && estChargesCheckbox.checked) params.set("include_charges", "true");
    if (beMinInput.value !== "") params.set("be_min", beMinInput.value);
    if (selectedSide === "BUY" && beMaxInput && beMaxInput.value !== "") {
      params.set("be_max", beMaxInput.value);
    }
    if (roiMinInput.value !== "") params.set("roi_min", roiMinInput.value);
    params.set("option_type", selectedType);
    params.set("side", selectedSide);
    if (sellScenarioSelect) params.set("sell_scenario", sellScenarioSelect.value || "flat");
    params.set("sort", currentSort || sortSelect.value || "classification");
    params.set("page", String(currentPage));
    params.set("page_size", String(pageSizeSelect.value || "50"));
    if (selectedClass !== "ALL") params.set("classification", selectedClass);
    if (includeInterval) params.set("interval", String(getRefreshInterval()));
    return params.toString();
  }

  function renderSymbols(symbols, selected) {
    const list = symbols || [];
    const key = list.join(",");
    if (key === lastSymbolsKey) return;
    lastSymbolsKey = key;
    allAvailableSymbols = list.slice();

    const current = savedSymbolPending || selected || stockSelect.value || "ALL";
    savedSymbolPending = null;
    if (current && current !== "ALL" && selectedSymbolsSet.size === 0) {
      selectedSymbolsSet = new Set(
        String(current)
          .split(",")
          .map((s) => s.trim().toUpperCase())
          .filter((s) => list.includes(s))
      );
    }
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
    syncMultiSelectButton();
    renderMultiSelectList();
    syncStockLockState();
  }

  function renderDataDates(dates, selected) {
    if (!dataDateSelect) return;
    const list = dates || [];
    const curVal =
      savedDataDatePending ||
      (selected && selected !== "live" ? selected : (dataDateSelect.value || "live"));
    savedDataDatePending = null;
    const key = `${list.join(",")}|${curVal}`;
    if (key === lastDataDatesKey) return;
    lastDataDatesKey = key;

    dataDateSelect.innerHTML = "";
    const liveOpt = document.createElement("option");
    liveOpt.value = "live";
    liveOpt.textContent = "Live";
    if (curVal === "live") liveOpt.selected = true;
    dataDateSelect.appendChild(liveOpt);

    for (const d of list) {
      const opt = document.createElement("option");
      opt.value = d;
      opt.textContent = d;
      if (d === curVal) opt.selected = true;
      dataDateSelect.appendChild(opt);
    }
  }

  function renderExpiries(expiries, selected, expiriesBySymbol) {
    const list = expiries || [];
    const effSelected =
      savedExpiryPending && (list.includes(savedExpiryPending) || savedExpiryPending === "ALL")
        ? savedExpiryPending
        : selected;
    savedExpiryPending = null;
    const bySym = expiriesBySymbol || {};
    const symKeys = Object.keys(bySym).sort();
    const key = `${list.join(",")}|${effSelected || ""}|${symKeys.length <= 10 ? symKeys.join(",") : symKeys.length}`;
    if (key === lastExpiriesKey) return;
    lastExpiriesKey = key;

    expirySelect.innerHTML = "";
    if (list.length === 0) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No valid expiries";
      expirySelect.appendChild(opt);
      return;
    }
    if (symKeys.length > 1 && symKeys.length <= 10) {
      for (const sym of symKeys) {
        const grp = document.createElement("optgroup");
        grp.label = sym;
        for (const exp of bySym[sym] || []) {
          const opt = document.createElement("option");
          opt.value = exp;
          opt.textContent = exp;
          if (exp === effSelected) opt.selected = true;
          grp.appendChild(opt);
        }
        expirySelect.appendChild(grp);
      }
    } else {
      for (const exp of list) {
        const opt = document.createElement("option");
        opt.value = exp;
        opt.textContent = exp;
        if (exp === effSelected) opt.selected = true;
        expirySelect.appendChild(opt);
      }
    }
    const allExp = document.createElement("option");
    allExp.value = "ALL";
    allExp.textContent = "All Expiries";
    if ((effSelected === null && expirySelect.value === "ALL") || effSelected === "ALL") allExp.selected = true;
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

  function freshnessDotClass(ageSec) {
    if (ageSec === null || ageSec === undefined) return "dot-grey";
    if (ageSec < 3) return "dot-green";
    if (ageSec < 15) return "dot-amber";
    return "dot-grey";
  }

  function setCellText(td, text, cls, allowFlash = false) {
    if (td.className !== cls) td.className = cls;
    if (td.textContent !== text) {
      const hadPrev = td.dataset.hasVal === "1";
      td.textContent = text;
      td.dataset.hasVal = "1";
      if (allowFlash && hadPrev) {
        flashCell(td);
      }
    }
  }

  const prefersReducedMotion =
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  if (tbody) tbody.classList.add("tbody-fade");

  function flashCell(td) {
    if (prefersReducedMotion) return;
    td.classList.remove("cell-flash");
    void td.offsetWidth;
    td.classList.add("cell-flash");
  }

  function setCompositeCell(td, key, renderFn, allowFlash = false) {
    const prevKey = td.dataset.valKey;
    const hadPrev = prevKey !== undefined;
    if (prevKey !== key) {
      td.dataset.valKey = key;
      renderFn();
      if (allowFlash && hadPrev) {
        flashCell(td);
      }
    }
  }

  function updateRowElement(tr, row) {
    const isNewRow = tr.dataset.rendered !== "1";
    const allowFlash = !isNewRow;
    tr.dataset.rendered = "1";
    const { rowClass, badgeClass } = classificationMeta(row.classification);
    if (tr.className !== rowClass) tr.className = rowClass;

    while (tr.children.length < 15) {
      tr.appendChild(document.createElement("td"));
    }
    const cells = tr.children;

    // 0: Freshness dot + Stock + Data time + Old/Cash badge (XSS-safe textContent)
    cells[0].className = "";
    const rowTimeIso = row.last_trade_time || row.updated_at || "";
    const isIdx = Boolean(row.is_index || INDEX_SET.has(row.symbol));
    const stockKey = `${row.symbol}|${row.price_age_seconds}|${rowTimeIso}|${row.is_old ? 1 : 0}|${isIdx ? 1 : 0}`;
    setCompositeCell(
      cells[0],
      stockKey,
      () => {
        cells[0].textContent = "";
        const topLine = document.createElement("div");
        const dot = document.createElement("span");
        dot.className = `fresh-dot ${freshnessDotClass(row.price_age_seconds)}`;
        dot.title =
          row.price_age_seconds !== null && row.price_age_seconds !== undefined
            ? `Age: ${row.price_age_seconds}s`
            : "Age unknown";
        const strong = document.createElement("strong");
        strong.textContent = row.symbol;
        topLine.appendChild(dot);
        topLine.appendChild(strong);
        if (isIdx) {
          const idxBadge = document.createElement("span");
          idxBadge.className = "badge badge-info";
          idxBadge.style.marginLeft = "0.35rem";
          idxBadge.textContent = "Cash";
          idxBadge.title = "Index option (cash-settled)";
          topLine.appendChild(idxBadge);
        }
        if (row.is_old) {
          const oldBadge = document.createElement("span");
          oldBadge.className = "badge badge-partial";
          oldBadge.style.marginLeft = "0.35rem";
          oldBadge.textContent = "Old";
          oldBadge.title = "Saved price is old (older than 15m or from an earlier day)";
          topLine.appendChild(oldBadge);
        }
        cells[0].appendChild(topLine);

        const timeSub = document.createElement("div");
        timeSub.className = "muted small-text";
        timeSub.textContent = fmtRowTimeIST(rowTimeIso);
        cells[0].appendChild(timeSub);
      },
      false
    );

    // 1: Expiry
    setCellText(cells[1], row.expiry || "No data", "", false);
    // 2: Spot
    setCellText(
      cells[2],
      row.spot_price !== null && row.spot_price !== undefined ? fmtNum(row.spot_price, 2) : "No data",
      "num",
      allowFlash
    );
    // 3: Strike
    setCellText(cells[3], fmtInt(row.strike), "num", false);
    // 4: CE/PE
    setCellText(cells[4], row.option_type, "", false);
    // 5: LTP
    setCellText(
      cells[5],
      row.ltp !== null && row.ltp !== undefined ? fmtNum(row.ltp, 2) : "No data",
      "num",
      allowFlash
    );
    // 6: BE
    setCellText(
      cells[6],
      row.break_even !== null && row.break_even !== undefined ? fmtNum(row.break_even, 2) : "No data",
      "num",
      allowFlash
    );
    // 7: Signed BE % + tooltip
    let beText = "No data";
    if (row.be_pct !== null && row.be_pct !== undefined) {
      const sign = row.be_pct > 0 ? "+" : "";
      beText = `${sign}${fmtNum(row.be_pct, 2)}%`;
    }
    setCellText(cells[7], beText, "num", allowFlash);
    cells[7].title = "Move needed to break even. Negative = already in the money.";

    // 8: ROI % + exact 2-decimal target subtitle + Unrealistic target / Thin edge tags (XSS-safe)
    const roiClass =
      row.roi_pct === null || row.roi_pct === undefined
        ? "num"
        : row.roi_pct >= 0
          ? "num pos"
          : "num neg";
    if (cells[8].className !== roiClass) cells[8].className = roiClass;
    const roiKey = `${row.roi_pct}|${row.target_used}|${row.roi_warn}|${row.thin_edge}`;
    setCompositeCell(
      cells[8],
      roiKey,
      () => {
        cells[8].textContent = "";
        const roiMain = document.createElement("div");
        roiMain.textContent =
          row.roi_pct !== null && row.roi_pct !== undefined ? fmtNum(row.roi_pct, 2) + "%" : "No data";
        cells[8].appendChild(roiMain);
        if (row.target_used !== null && row.target_used !== undefined) {
          const tSub = document.createElement("div");
          tSub.className = "muted small-text";
          tSub.textContent = `target ${fmtNum(row.target_used, 2)}`;
          cells[8].appendChild(tSub);
        }
        if (row.roi_warn) {
          const warnTag = document.createElement("span");
          warnTag.className = "badge badge-partial";
          warnTag.textContent = "Unrealistic target";
          cells[8].appendChild(warnTag);
        }
        if (row.thin_edge) {
          const thinTag = document.createElement("span");
          thinTag.className = "badge badge-partial";
          thinTag.style.marginLeft = row.roi_warn ? "0.25rem" : "0";
          thinTag.textContent = "Thin edge";
          thinTag.title = "ROI here comes almost entirely from the assumed move";
          cells[8].appendChild(thinTag);
        }
      },
      allowFlash
    );

    // 9: Profit @ target (Rs)
    const profClass =
      row.profit_at_target === null || row.profit_at_target === undefined
        ? "num"
        : row.profit_at_target >= 0
          ? "num pos"
          : "num neg";
    const profText =
      row.profit_at_target !== null && row.profit_at_target !== undefined
        ? (row.profit_at_target >= 0 ? "₹" : "-₹") + fmtNum(Math.abs(row.profit_at_target), 2)
        : "No data";
    setCellText(cells[9], profText, profClass, allowFlash);

    // 10: Net ROI % (after entry + exit charges)
    const netRoiClass =
      row.net_roi_pct === null || row.net_roi_pct === undefined
        ? "num"
        : row.net_roi_pct >= 0
          ? "num pos"
          : "num neg";
    const netRoiText =
      row.net_roi_pct !== null && row.net_roi_pct !== undefined ? fmtNum(row.net_roi_pct, 2) + "%" : "No data";
    setCellText(cells[10], netRoiText, netRoiClass, allowFlash);

    // 11: Net Profit (Rs) (after entry + exit charges)
    const netProfClass =
      row.net_profit === null || row.net_profit === undefined
        ? "num"
        : row.net_profit >= 0
          ? "num pos"
          : "num neg";
    const netProfText =
      row.net_profit !== null && row.net_profit !== undefined
        ? (row.net_profit >= 0 ? "₹" : "-₹") + fmtNum(Math.abs(row.net_profit), 2)
        : "No data";
    setCellText(cells[11], netProfText, netProfClass, allowFlash);

    // 12: Cost / Margin (always LTP * lot for BUY without charges added; blocked margin for SELL)
    let marginText = "No data";
    if (row.margin !== null && row.margin !== undefined) {
      marginText = "₹" + fmtNum(row.margin, 2);
    } else if (selectedSide === "SELL") {
      marginText =
        row.no_data_reason === "margin pending"
          ? "Fetching margin..."
          : `Needs Upstox margin (${row.no_data_reason || "unavailable"})`;
    }
    if (cells[12].className !== "num") cells[12].className = "num";
    const marginKey = `${marginText}|${row.lot_size}|${row.est_charges}|${row.loss_if_worthless}`;
    setCompositeCell(
      cells[12],
      marginKey,
      () => {
        cells[12].textContent = "";
        const marginMain = document.createElement("div");
        marginMain.textContent = marginText;
        cells[12].appendChild(marginMain);
        if (row.lot_size !== null && row.lot_size !== undefined) {
          const lotSub = document.createElement("div");
          lotSub.className = "muted small-text";
          lotSub.textContent =
            row.est_charges !== null && row.est_charges !== undefined
              ? `lot ${fmtInt(row.lot_size)} (+₹${fmtNum(row.est_charges, 2)} est.)`
              : `lot ${fmtInt(row.lot_size)}`;
          cells[12].appendChild(lotSub);
        }
        if (selectedSide === "BUY" && row.loss_if_worthless !== null && row.loss_if_worthless !== undefined) {
          const lossSub = document.createElement("div");
          lossSub.className = "muted small-text";
          lossSub.textContent = `Loss if expires worthless: ₹${fmtNum(row.loss_if_worthless, 2)}`;
          cells[12].appendChild(lossSub);
        }
        if (row.margin_fetched_at) {
          const tsSub = document.createElement("div");
          tsSub.className = "muted small-text";
          tsSub.textContent = `Fetched ${row.margin_fetched_at}`;
          cells[12].appendChild(tsSub);
        }
      },
      allowFlash
    );
    const marginTip =
      selectedSide === "BUY"
        ? `Maximum loss for a buyer (source: ${row.margin_source || "premium"})`
        : `Margin source: ${row.margin_source || "unavailable"}`;
    if (cells[12].title !== marginTip) cells[12].title = marginTip;

    // 13: Class + optional Check price badge + no_data_reason (XSS-safe)
    if (cells[13].className !== "") cells[13].className = "";
    const clsKey = `${row.classification}|${row.price_quality}|${row.no_data_reason || ""}`;
    setCompositeCell(
      cells[13],
      clsKey,
      () => {
        cells[13].textContent = "";
        const badge = document.createElement("span");
        badge.className = `badge ${badgeClass}`;
        badge.textContent = row.classification;
        cells[13].appendChild(badge);

        if (row.price_quality === "SUSPECT") {
          const suspectBadge = document.createElement("span");
          suspectBadge.className = "badge badge-partial";
          suspectBadge.style.marginLeft = "0.35rem";
          suspectBadge.textContent = "Check price";
          cells[13].appendChild(suspectBadge);
        }

        if (row.no_data_reason) {
          badge.title = row.no_data_reason;
          cells[13].title = row.no_data_reason;
          const reasonEl = document.createElement("div");
          reasonEl.className = "muted small-text no-data-reason";
          reasonEl.textContent = row.no_data_reason;
          cells[13].appendChild(reasonEl);
        } else {
          badge.title = "";
          cells[13].title = "";
        }
      },
      allowFlash
    );

    // 14: Watchlist Star button
    const starKey = `${row.symbol}|${row.expiry}|${row.strike}|${row.option_type}`;
    const isStarred = starredKeys.has(starKey);
    let starBtn = cells[14].querySelector("button.star-btn");
    if (!starBtn) {
      cells[14].textContent = "";
      starBtn = document.createElement("button");
      starBtn.type = "button";
      starBtn.className = "star-btn";
      cells[14].appendChild(starBtn);
    }
    starBtn.textContent = isStarred ? "★" : "☆";
    starBtn.classList.toggle("active", isStarred);
    starBtn.title = isStarred ? "Remove from Default Watchlist" : "Add to Default Watchlist";
    starBtn.onclick = async () => {
      try {
        const resp = await fetch("/api/watchlist/star", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            watchlist_name: "Default",
            item_type: "CONTRACT",
            symbol: row.symbol,
            expiry: row.expiry,
            strike: row.strike,
            option_type: row.option_type,
          }),
        });
        if (resp.ok) {
          const wl = await resp.json();
          starredKeys = new Set(wl.starred_keys || []);
          const nowStarred = starredKeys.has(starKey);
          starBtn.textContent = nowStarred ? "★" : "☆";
          starBtn.classList.toggle("active", nowStarred);
        }
      } catch {
        // Ignore star toggle network error
      }
    };
  }

  function emptyStateDetail(data) {
    if (data.instruments_loading) {
      return {
        title: "Loading instruments...",
        nextStep: "Downloading the NSE F&O contract list. This usually finishes in a few seconds.",
      };
    }
    if (data.margin_fetching && data.margin_total > 0) {
      return {
        title: `Fetching margin ${data.margin_fetched || 0} of ${data.margin_total}...`,
        nextStep: "Waiting for Upstox margin quotes before classifying SELL contracts.",
      };
    }
    if ((data.side || selectedSide) === "SELL" && data.margin_reason) {
      const nextStep =
        data.margin_reason === "Market closed"
          ? "Switch Side to BUY to view saved contracts, or check back during market hours (09:15–15:30 IST)."
          : "Open Settings to connect an Upstox token, or switch Side to BUY.";
      return {
        title: `${data.margin_reason} — SELL margin unavailable (${data.total_matching || 0} matching rows)`,
        nextStep,
      };
    }
    if (data.total_matching > 0) {
      return {
        title: `No match (${data.total_matching} contracts hidden by filters)`,
        nextStep: "Lower BE Min % or ROI Min %, or switch CE / PE to All and click Shortlist.",
      };
    }
    if (!data.upstox_connected || data.needs_relogin) {
      return {
        title: "Upstox not connected",
        nextStep: "Open Settings to save an Analytics Token or log in with Upstox OAuth.",
      };
    }
    if (!data.market_open) {
      return {
        title: "Market closed",
        nextStep: "No saved contracts found. Live updates resume at 09:15 IST on the next trading day.",
      };
    }
    return {
      title: "No match",
      nextStep: "Adjust your filters and click Shortlist to search again.",
    };
  }

  function renderKpis(data) {
    const qEl = document.getElementById("stock-kpi-qualified");
    const qSub = document.getElementById("stock-kpi-qualified-sub");
    const roiEl = document.getElementById("stock-kpi-best-roi");
    const roiSub = document.getElementById("stock-kpi-best-roi-sub");
    const profEl = document.getElementById("stock-kpi-best-profit");
    const profSub = document.getElementById("stock-kpi-best-profit-sub");
    if (!qEl || !roiEl || !profEl) return;

    const counts = data.counts || {};
    const qualifiedCount = counts.QUALIFIED || 0;
    const totalMatching = data.total_matching ?? (data.rows || []).length;
    qEl.textContent = String(qualifiedCount);
    if (qSub) qSub.textContent = `of ${totalMatching} contracts`;

    const rows = data.rows || [];
    let bestRoiRow = null;
    let bestProfitRow = null;
    let bestProfitVal = -Infinity;
    for (const r of rows) {
      if (r.is_old || r.roi_warn || r.price_quality === "SUSPECT") continue;
      if (r.roi_pct !== null && r.roi_pct !== undefined) {
        if (!bestRoiRow || r.roi_pct > bestRoiRow.roi_pct) bestRoiRow = r;
      }
      const pVal = r.net_profit !== null && r.net_profit !== undefined ? r.net_profit : r.profit_at_target;
      if (pVal !== null && pVal !== undefined && pVal > bestProfitVal) {
        bestProfitVal = pVal;
        bestProfitRow = r;
      }
    }

    const hasServerRoi = data.best_roi_pct !== null && data.best_roi_pct !== undefined;
    const hasServerProfit = data.best_net_profit !== null && data.best_net_profit !== undefined;
    if (hasServerRoi) {
      roiEl.textContent = `${fmtNum(data.best_roi_pct, 2)}%`;
      roiEl.className = `kpi-value ${data.best_roi_pct >= 0 ? "kpi-pos" : "kpi-neg"}`;
      if (roiSub) roiSub.textContent = data.best_roi_label || "All matching";
    } else if (bestRoiRow) {
      roiEl.textContent = `${fmtNum(bestRoiRow.roi_pct, 2)}%`;
      roiEl.className = `kpi-value ${bestRoiRow.roi_pct >= 0 ? "kpi-pos" : "kpi-neg"}`;
      if (roiSub) roiSub.textContent = `${bestRoiRow.symbol} ${fmtInt(bestRoiRow.strike)} ${bestRoiRow.option_type}`;
    } else {
      roiEl.textContent = "—";
      roiEl.className = "kpi-value";
      if (roiSub) roiSub.textContent = "No data";
    }

    if (hasServerProfit) {
      const sign = data.best_net_profit < 0 ? "-" : "";
      profEl.textContent = `${sign}₹${fmtNum(Math.abs(data.best_net_profit), 2)}`;
      profEl.className = `kpi-value ${data.best_net_profit >= 0 ? "kpi-pos" : "kpi-neg"}`;
      if (profSub) profSub.textContent = data.best_net_profit_label || "All matching";
    } else if (bestProfitRow) {
      const sign = bestProfitVal < 0 ? "-" : "";
      profEl.textContent = `${sign}₹${fmtNum(Math.abs(bestProfitVal), 2)}`;
      profEl.className = `kpi-value ${bestProfitVal >= 0 ? "kpi-pos" : "kpi-neg"}`;
      if (profSub) profSub.textContent = `${bestProfitRow.symbol} ${fmtInt(bestProfitRow.strike)} ${bestProfitRow.option_type}`;
    } else {
      profEl.textContent = "—";
      profEl.className = "kpi-value";
      if (profSub) profSub.textContent = "No data";
    }
  }

  function renderSkeleton(force = false) {
    if (!tbody || (!force && tbody.querySelector("tr[data-key]"))) return;
    tbody.innerHTML = "";
    for (let i = 0; i < 5; i += 1) {
      const tr = document.createElement("tr");
      tr.className = "skeleton-row";
      const td = document.createElement("td");
      td.colSpan = 15;
      const bar = document.createElement("span");
      bar.className = "skeleton-bar";
      td.appendChild(bar);
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
  }

  function renderTable(data) {
    const list = data.rows || [];
    if (list.length === 0) {
      tbody.innerHTML = "";
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 15;
      td.className = "empty-cell";
      const detail = emptyStateDetail(data);
      const wrap = document.createElement("div");
      wrap.className = "empty-state";
      const titleEl = document.createElement("div");
      titleEl.className = "empty-state-title";
      titleEl.textContent = detail.title;
      const nextEl = document.createElement("div");
      nextEl.className = "empty-state-next";
      nextEl.textContent = detail.nextStep;
      wrap.appendChild(titleEl);
      wrap.appendChild(nextEl);
      td.appendChild(wrap);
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

  function reportVisibleSymbols(rows) {
    const syms = Array.from(new Set((rows || []).map((r) => r.symbol))).sort();
    const key = syms.join(",");
    if (key === lastVisibleSentKey) return;
    lastVisibleSentKey = key;
    fetch("/api/stocks/visible", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ symbols: syms }),
    }).catch(() => { });
  }

  function applyPayload(data) {
    marketBadge.textContent = data.market_label;
    marketBadge.className = `badge ${data.market_open ? "badge-open" : "badge-closed"}`;
    closedNote.classList.toggle("hidden", data.market_open);
    reloginLink.classList.toggle("hidden", !data.needs_relogin);
    throttledBadge.classList.toggle("hidden", !data.throttled);

    const isSell = (data.side || selectedSide) === "SELL";
    if (thRoi) {
      thRoi.title = isSell
        ? "Return on blocked SELL margin at target price"
        : "ROI = (value at target - LTP) / LTP. Value at target = intrinsic value only.";
    }
    if (thMargin) {
      thMargin.title = isSell ? "Blocked SPAN + exposure margin" : "Maximum loss for a buyer";
    }
    renderSortArrows();
    if (moveHistOpt) {
      const avail = Boolean(data.historical_moves_available);
      moveHistOpt.disabled = !avail;
      moveHistOpt.title = avail
        ? "Median monthly move from Upstox historical candles"
        : "Connect Upstox token to use historical monthly move";
    }
    if (sellScenarioNote) {
      sellScenarioNote.classList.toggle("hidden", !isSell);
      const scenLabel = (data.sell_scenario || "flat") === "adverse" ? "Adverse move" : "Stays flat";
      sellScenarioNote.textContent = `SELL scenario: ${scenLabel}`;
    }

    if (data.warning) {
      showAlert(data.warning, "error");
      shownWarning = data.warning;
    } else if (shownWarning) {
      if (alertBanner.textContent === shownWarning) clearAlert();
      shownWarning = null;
    }

    renderSymbols(data.symbols, data.selected_symbol);
    renderExpiries(data.expiries, data.selected_expiry, data.expiries_by_symbol);
    renderDataDates(data.available_data_dates, data.data_date);

    if (dataDateBanner) {
      if (data.data_date && data.data_date !== "live") {
        const lotNote = data.lot_size_note ? ` — ${data.lot_size_note}` : "";
        dataDateBanner.textContent = `Historical data for ${data.data_date}${lotNote}`;
        dataDateBanner.classList.remove("hidden");
      } else {
        dataDateBanner.classList.add("hidden");
        dataDateBanner.textContent = "";
      }
    }

    if (histPollTimer) {
      clearTimeout(histPollTimer);
      histPollTimer = null;
    }

    const counts = data.counts || {};
    classSummary.textContent = `${counts.QUALIFIED || 0} Qualified / ${counts.PARTIAL || 0} Partial / ${counts.REJECTED || 0} Rejected / ${counts["NO DATA"] || 0} No data`;

    const shownTotal = data.total_rows ?? (data.rows || []).length;
    const totalMatching = data.total_matching ?? shownTotal;
    if (data.hist_job_running) {
      shortlistLine.textContent = `Fetching historical data: ${data.hist_job_done || 0} of ${data.hist_job_total || 0} stocks...`;
      histPollTimer = setTimeout(() => loadStocks(), 1200);
    } else if (data.margin_fetching && data.margin_total > 0) {
      shortlistLine.textContent = `Fetching margin ${data.margin_fetched || 0} of ${data.margin_total}`;
    } else if (isSell && data.margin_reason) {
      shortlistLine.textContent = `${shownTotal} contracts shortlisted from ${totalMatching} (${data.margin_reason})`;
    } else {
      shortlistLine.textContent = `${shownTotal} contracts shortlisted from ${totalMatching}`;
    }
    if (staleHiddenNote) {
      const staleCnt = data.stale_hidden_count || 0;
      staleHiddenNote.classList.toggle("hidden", staleCnt <= 0);
      staleHiddenNote.textContent = staleCnt > 0 ? `${staleCnt} rows hidden as stale` : "";
    }

    const newestIso = newestUpdatedAt(data.rows);
    const fetchIso = data.last_fetch_time || newestIso;
    const fetchIst = fmtIST(fetchIso);
    const spotIst = fmtIST(newestIso);
    spotNote.textContent = `Spot as of ${spotIst}`;

    const hotSec = Math.round(data.hot_poll_seconds || 1);
    const warmSec = Math.round(data.warm_sweep_seconds || 10);
    statusLine.textContent = `Loaded ${data.stocks_loaded || 0} of ${data.stocks_total || 0} F&O stocks | Last fetch ${fetchIst} | Hot: ${data.hot_count || 0} stocks @${hotSec}s | Others @${warmSec}s`;

    if (instrumentsDateEl) {
      instrumentsDateEl.textContent = `Instruments updated ${fmtIST(data.instruments_updated_at)}`;
    }
    if (incompleteNote) {
      incompleteNote.classList.toggle("hidden", !data.data_incomplete);
      incompleteNote.textContent = data.data_incomplete_message || "";
    }
    if (pollerFooter) {
      const pState = data.poller_state || "stopped";
      const pReason = data.poller_reason ? ` (${data.poller_reason})` : "";
      const pErr = data.poller_last_error
        ? ` | Last error: ${data.poller_last_error} @ ${fmtIST(data.poller_last_error_time)}`
        : "";
      pollerFooter.textContent = `Poller: ${pState}${pReason}${pErr}`;
    }

    // Delayed badge based strictly on server-side last_fetch_time (never rows[0])
    if (data.last_fetch_time) {
      const ageSec = (Date.now() - new Date(data.last_fetch_time).getTime()) / 1000;
      const threshold = 3 * (data.poll_seconds || getRefreshInterval());
      delayedBadge.classList.toggle("hidden", !data.market_open || ageSec <= threshold);
    } else {
      delayedBadge.classList.add("hidden");
    }

    // Pagination controls
    const totalPages = Math.max(1, Math.ceil(shownTotal / (data.page_size || 50)));
    currentPage = Math.min(data.page || 1, totalPages);
    pageInfo.textContent = `Page ${currentPage} of ${totalPages}`;
    prevBtn.disabled = currentPage <= 1;
    nextBtn.disabled = currentPage >= totalPages;

    renderKpis(data);
    renderTable(data);
    reportVisibleSymbols(data.rows);
  }

  let progressTimer = null;
  let feedLost = false;
  let shownWarning = null;
  let loadSeq = 0;

  async function loadStocks(isFilterChange = false) {
    const seq = ++loadSeq;
    clearAlert();
    if (tbody && isFilterChange) tbody.classList.add("tbody-fading");
    const skelTimer = isFilterChange
      ? setTimeout(() => renderSkeleton(true), 120)
      : null;
    if (!isFilterChange) renderSkeleton(false);
    // Only one status poll at a time, even if loads overlap
    if (progressTimer) clearInterval(progressTimer);
    if (selectedSide === "SELL") {
      shortlistLine.textContent = "Fetching margin...";
      progressTimer = setInterval(async () => {
        try {
          const sr = await fetch("/api/status");
          if (sr.ok) {
            const st = await sr.json();
            if (st.margin_fetching && st.margin_total > 0) {
              shortlistLine.textContent = `Fetching margin ${st.margin_fetched || 0} of ${st.margin_total}`;
            }
          }
        } catch {
          // Ignore progress poll errors
        }
      }, 2000);
    }
    try {
      const qs = buildQuery(false);
      const resp = await fetch(`/api/stocks/options${qs ? "?" + qs : ""}`);
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || "Failed to load stock options.");
      }
      const data = await resp.json();
      // A newer load (e.g. Buy/Sell switch) has started: drop this late response
      if (seq !== loadSeq) return;
      applyPayload(data);
    } catch (err) {
      if (seq === loadSeq) showAlert(err.message);
    } finally {
      if (skelTimer) clearTimeout(skelTimer);
      if (seq !== loadSeq) return;
      if (tbody) tbody.classList.remove("tbody-fading");
      if (progressTimer) clearInterval(progressTimer);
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
    const qs = buildQuery(true);
    const url = `${proto}//${window.location.host}/ws/stocks${qs ? "?" + qs : ""}`;

    try {
      ws = new WebSocket(url);
      ws.onmessage = (event) => {
        if (dataDateSelect && dataDateSelect.value && dataDateSelect.value !== "live") return;
        try {
          applyPayload(JSON.parse(event.data));
        } catch {
          // Ignore malformed frame
        }
      };
      ws.onopen = () => {
        if (feedLost) clearAlert();
        feedLost = false;
      };
      ws.onclose = async () => {
        feedLost = true;
        showAlert("Live feed disconnected, retrying. Prices on screen may be old.");
        wsReconnectTimer = setTimeout(connectWebSocket, 3000);
        try {
          const res = await fetch("/api/status");
          if (res.status === 401) window.location.href = "/login";
        } catch {
          // Server unreachable: keep retrying
        }
      };
    } catch {
      // Fallback to manual/REST
    }
  }

  async function applyAndReconnect() {
    saveFilters();
    // Stop the old live feed first, so it can't redraw the previous view after a tap
    if (wsReconnectTimer) clearTimeout(wsReconnectTimer);
    wsReconnectTimer = null;
    if (ws) {
      ws.onmessage = null;
      ws.onclose = null;
      ws.close();
      ws = null;
    }
    await loadStocks(true);
    connectWebSocket();
  }

  function scheduleAutoApply() {
    currentPage = 1;
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(applyAndReconnect, 300);
  }

  function setActiveClassChip(clsValue) {
    selectedClass = clsValue;
    classChips.forEach((c) => {
      c.classList.toggle("active", c.dataset.class === clsValue);
    });
  }

  applyBtn.addEventListener("click", () =>
    withBusy(applyBtn, "Shortlisting…", async () => {
      currentPage = 1;
      const nextCls = includePartialCheckbox.checked ? "QUALIFIED,PARTIAL" : "QUALIFIED";
      setActiveClassChip(nextCls);
      await applyAndReconnect();
    })
  );

  showAllBtn.addEventListener("click", () =>
    withBusy(showAllBtn, "Loading…", async () => {
      currentPage = 1;
      setActiveClassChip("ALL");
      await applyAndReconnect();
    })
  );

  includePartialCheckbox.addEventListener("change", () => {
    if (selectedClass === "QUALIFIED" || selectedClass === "QUALIFIED,PARTIAL") {
      currentPage = 1;
      setActiveClassChip(includePartialCheckbox.checked ? "QUALIFIED,PARTIAL" : "QUALIFIED");
      applyAndReconnect();
    }
  });

  refreshSelect.addEventListener("change", () => {
    localStorage.setItem(REFRESH_STORAGE_KEY, refreshSelect.value);
    connectWebSocket();
  });

  sortSelect.addEventListener("change", () => {
    setSortValue(sortSelect.value);
    renderSortArrows();
    currentPage = 1;
    applyAndReconnect();
  });

  sortableHeaders.forEach((th) => {
    th.addEventListener("click", () => {
      const col = th.dataset.sortCol;
      if (!col) return;
      const defaultDir = col === "be_pct" || col === "margin" ? "asc" : "desc";
      let nextSort;
      if (currentSort === `${col}_asc` || (col === "margin" && currentSort === "margin")) {
        nextSort = `${col}_desc`;
      } else if (currentSort === `${col}_desc` || (col !== "margin" && currentSort === col)) {
        nextSort = `${col}_asc`;
      } else {
        nextSort = `${col}_${defaultDir}`;
      }
      setSortValue(nextSort);
      renderSortArrows();
      currentPage = 1;
      applyAndReconnect();
    });
  });

  if (sellScenarioSelect) {
    sellScenarioSelect.addEventListener("change", () => {
      currentPage = 1;
      applyAndReconnect();
    });
  }

  pageSizeSelect.addEventListener("change", () => {
    currentPage = 1;
    applyAndReconnect();
  });

  prevBtn.addEventListener("click", () => {
    if (currentPage > 1) {
      currentPage -= 1;
      applyAndReconnect();
    }
  });

  nextBtn.addEventListener("click", () => {
    currentPage += 1;
    applyAndReconnect();
  });

  if (msBtn && msPanel) {
    msBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      msPanel.classList.toggle("hidden");
      if (!msPanel.classList.contains("hidden") && msSearch) msSearch.focus();
    });
    document.addEventListener("click", (e) => {
      if (!msPanel.classList.contains("hidden") && !msPanel.contains(e.target) && e.target !== msBtn) {
        msPanel.classList.add("hidden");
      }
    });
  }
  if (msSearch) {
    msSearch.addEventListener("input", renderMultiSelectList);
  }
  if (msSelectAll) {
    msSelectAll.addEventListener("click", () => {
      const q = (msSearch ? msSearch.value : "").trim().toUpperCase();
      const targets = q ? allAvailableSymbols.filter((s) => s.includes(q)) : allAvailableSymbols;
      for (const s of targets) selectedSymbolsSet.add(s);
      syncMultiSelectButton();
      renderMultiSelectList();
      syncStockLockState();
      currentPage = 1;
      applyAndReconnect();
    });
  }
  if (msClear) {
    msClear.addEventListener("click", () => {
      selectedSymbolsSet.clear();
      syncMultiSelectButton();
      renderMultiSelectList();
      syncStockLockState();
      currentPage = 1;
      applyAndReconnect();
    });
  }

  stockSelect.addEventListener("change", () => {
    selectedSymbolsSet.clear();
    if (stockSelect.value && stockSelect.value !== "ALL") {
      selectedSymbolsSet.add(stockSelect.value);
    }
    syncMultiSelectButton();
    renderMultiSelectList();
    currentPage = 1;
    syncStockLockState();
    applyAndReconnect();
  });

  expirySelect.addEventListener("change", () => {
    currentPage = 1;
    applyAndReconnect();
  });

  if (dataDateSelect) {
    dataDateSelect.addEventListener("change", () => {
      currentPage = 1;
      loadStocks();
    });
  }

  resetSpotLink.addEventListener("click", (e) => {
    e.preventDefault();
    spotInput.value = "";
    applyAndReconnect();
  });

  resetTargetLink.addEventListener("click", (e) => {
    e.preventDefault();
    targetInput.value = "";
    applyAndReconnect();
  });

  if (estChargesCheckbox) {
    estChargesCheckbox.addEventListener("change", () => {
      currentPage = 1;
      applyAndReconnect();
    });
  }

  if (moveSourceSelect) {
    moveSourceSelect.addEventListener("change", () => {
      currentPage = 1;
      applyAndReconnect();
    });
  }

  if (targetModeSelect) {
    targetModeSelect.addEventListener("change", () => {
      currentPage = 1;
      applyAndReconnect();
    });
  }

  [
    searchInput,
    spotInput,
    targetInput,
    defaultMoveInput,
    indexMoveInput,
    extraMoveInput,
    maxStrikeInput,
    maxCostInput,
    minLtpInput,
    minOiInput,
    staleMinInput,
    beMinInput,
    beMaxInput,
    roiMinInput,
  ].forEach((input) => {
    if (!input) return;
    input.addEventListener("input", scheduleAutoApply);
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        currentPage = 1;
        if (debounceTimer) clearTimeout(debounceTimer);
        applyAndReconnect();
      }
    });
  });

  typeButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      typeButtons.forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      selectedType = btn.dataset.type;
      currentPage = 1;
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
      currentPage = 1;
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
    await withBusy(manualSubmitBtn, "Saving…", async () => {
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
    }).catch((err) => showAlert(err.message));
  });

  csvForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAlert();
    await withBusy(csvSubmitBtn, "Importing…", async () => {
      const fd = new FormData();
      if (csvFileInput.files && csvFileInput.files.length > 0) {
        fd.append("file", csvFileInput.files[0]);
      } else if (csvTextarea.value.trim()) {
        fd.append("csv_text", csvTextarea.value.trim());
      } else {
        throw new Error("Paste CSV text or choose a CSV file first.");
      }
      const resp = await fetch("/api/stocks/csv", { method: "POST", body: fd });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail?.message || data.detail || "CSV import failed.");
      showAlert(`Imported ${data.saved} stock row(s).`, "info");
      await loadStocks();
    }).catch((err) => showAlert(err.message));
  });

  async function loadSampleStocks() {
    if (!window.confirm("Add sample rows to the live table?")) return;
    clearAlert();
    const expiry = new Date(Date.now() + 30 * 86400000).toISOString().slice(0, 10);
    await withBusy(sampleBtn, "Loading…", async () => {
      const sample = [
        { symbol: "RELIANCE", expiry, strike: 1400, option_type: "CE", ltp: 45, spot_price: 1280, lot_size: 500 },
        { symbol: "RELIANCE", expiry, strike: 1300, option_type: "PE", ltp: 38, spot_price: 1280, lot_size: 500 },
        { symbol: "TCS", expiry, strike: 4500, option_type: "CE", ltp: 80, spot_price: 4000, lot_size: 175 },
        { symbol: "TCS", expiry, strike: 3900, option_type: "PE", ltp: 52, spot_price: 4000, lot_size: 175 },
        { symbol: "HDFCBANK", expiry, strike: 1800, option_type: "CE", ltp: null, spot_price: 1750, lot_size: 550 },
      ];
      const resp = await fetch("/api/stocks/manual", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(sample),
      });
      if (!resp.ok) throw new Error("Failed to load sample stocks.");
      targetInput.value = "";
      showAlert("Sample stock options loaded.", "info");
      await applyAndReconnect();
    }).catch((err) => showAlert(err.message));
  }

  sampleBtn.addEventListener("click", loadSampleStocks);

  clearBtn.addEventListener("click", () =>
    window.confirm("Delete all saved stock rows?") &&
    withBusy(clearBtn, "Clearing…", async () => {
      clearAlert();
      const resp = await fetch("/api/stocks", { method: "DELETE" });
      if (!resp.ok) throw new Error("Failed to clear stock rows.");
      showAlert("Cleared stock rows.", "info");
      await loadStocks();
    }).catch((err) => showAlert(err.message))
  );

  let initialAuthBanner = null;
  const initParams = new URLSearchParams(window.location.search);
  if (initParams.get("auth") === "ok") {
    initialAuthBanner = { msg: "Upstox connected successfully.", kind: "info" };
  } else if (initParams.get("auth_error")) {
    initialAuthBanner = { msg: `Upstox login failed: ${initParams.get("auth_error")}`, kind: "error" };
  }

  syncStockLockState();
  const chatToggleBtn = document.getElementById("stock-chat-toggle-btn");
  const chatCloseBtn = document.getElementById("stock-chat-close-btn");
  const chatPanel = document.getElementById("stock-chat-panel");
  const chatLog = document.getElementById("stock-chat-log");
  const chatForm = document.getElementById("stock-chat-form");
  const chatInput = document.getElementById("stock-chat-input");
  const chatSendBtn = document.getElementById("stock-chat-send-btn");

  function appendChatMsg(text, who) {
    if (!chatLog) return;
    const div = document.createElement("div");
    div.className = `chat-msg ${who === "user" ? "chat-user" : "chat-bot"}`;
    div.textContent = text;
    chatLog.appendChild(div);
    chatLog.scrollTop = chatLog.scrollHeight;
  }

  if (chatToggleBtn && chatPanel) {
    chatToggleBtn.addEventListener("click", () => {
      chatPanel.classList.toggle("hidden");
      if (!chatPanel.classList.contains("hidden") && chatInput) chatInput.focus();
    });
  }
  if (chatCloseBtn && chatPanel) {
    chatCloseBtn.addEventListener("click", () => chatPanel.classList.add("hidden"));
  }
  if (chatForm && chatInput) {
    chatForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const msg = chatInput.value.trim();
      if (!msg) return;
      appendChatMsg(msg, "user");
      chatInput.value = "";
      if (chatSendBtn) chatSendBtn.disabled = true;
      try {
        const resp = await fetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message: msg }),
        });
        const data = await resp.json().catch(() => ({}));
        appendChatMsg(resp.ok ? (data.reply || "Done.") : (data.detail || "Chat error."), "bot");
      } catch {
        appendChatMsg("Network error.", "bot");
      } finally {
        if (chatSendBtn) chatSendBtn.disabled = false;
      }
    });
  }

  fetch("/api/watchlist")
    .then((r) => (r.ok ? r.json() : null))
    .then((wl) => {
      if (wl && wl.starred_keys) starredKeys = new Set(wl.starred_keys);
    })
    .catch(() => { });
  restoreFilters();
  renderSortArrows();
  loadStocks().then(() => {
    if (initialAuthBanner) {
      showAlert(initialAuthBanner.msg, initialAuthBanner.kind);
    }
    connectWebSocket();
  });
})();
