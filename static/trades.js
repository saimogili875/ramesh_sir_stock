(() => {
  const tradeForm = document.getElementById("trade-form");
  const tbody = document.getElementById("trades-tbody");
  const alertBanner = document.getElementById("alert-banner");
  const statRealized = document.getElementById("stat-realized");
  const statUnrealized = document.getElementById("stat-unrealized");
  const statNet = document.getElementById("stat-net");
  const statCounts = document.getElementById("stat-counts");
  const payoffTitle = document.getElementById("payoff-title");
  const payoffBe = document.getElementById("payoff-be");
  const canvas = document.getElementById("payoff-canvas");

  let payoffChart = null;

  function showAlert(message, kind = "error") {
    alertBanner.textContent = message;
    alertBanner.className = `alert ${kind === "info" ? "alert-info" : "alert-error"}`;
  }

  function clearAlert() {
    alertBanner.textContent = "";
    alertBanner.className = "alert hidden";
  }

  function fmtCurrency(val) {
    if (val === null || val === undefined || Number.isNaN(val)) return "—";
    const num = Number(val);
    const sign = num > 0 ? "+" : "";
    return `${sign}₹${num.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  }

  function setStat(el, val) {
    el.textContent = fmtCurrency(val);
    el.className = `stat-value ${val > 0 ? "pos" : val < 0 ? "neg" : ""}`;
  }

  function renderSummary(trades) {
    let realized = 0;
    let unrealized = 0;
    let openCount = 0;
    let closedCount = 0;

    for (const t of trades) {
      if (t.status === "CLOSED") {
        closedCount += 1;
        if (t.pnl !== null && t.pnl !== undefined) realized += t.pnl;
      } else {
        openCount += 1;
        if (t.pnl !== null && t.pnl !== undefined) unrealized += t.pnl;
      }
    }

    setStat(statRealized, realized);
    setStat(statUnrealized, unrealized);
    setStat(statNet, realized + unrealized);
    statCounts.textContent = `${openCount} / ${closedCount}`;
  }

  async function loadPayoff(tradeId) {
    clearAlert();
    try {
      const resp = await fetch(`/api/trades/${tradeId}/payoff`);
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || "Failed to load payoff curve.");
      }
      const data = await resp.json();
      payoffTitle.textContent = `Payoff at Expiry: ${data.label}`;
      payoffBe.textContent = `Break-Even: ${data.break_even}`;

      const labels = data.points.map((p) => p.nifty);
      const values = data.points.map((p) => p.profit);

      if (payoffChart) {
        payoffChart.destroy();
      }

      payoffChart = new Chart(canvas, {
        type: "line",
        data: {
          labels,
          datasets: [
            {
              label: "Profit / Loss (₹)",
              data: values,
              borderColor: "#3b82f6",
              backgroundColor: "rgba(59, 130, 246, 0.12)",
              fill: true,
              tension: 0.1,
              pointRadius: 3,
              segment: {
                borderColor: (ctx) =>
                  ctx.p0.parsed.y >= 0 && ctx.p1.parsed.y >= 0 ? "#4ade80" : "#f87171",
              },
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { labels: { color: "#f1f5f9" } },
          },
          scales: {
            x: {
              title: { display: true, text: "Nifty Level at Expiry", color: "#94a3b8" },
              ticks: { color: "#94a3b8" },
              grid: { color: "rgba(148, 163, 184, 0.1)" },
            },
            y: {
              title: { display: true, text: "Profit / Loss (₹)", color: "#94a3b8" },
              ticks: { color: "#94a3b8" },
              grid: {
                color: (ctx) =>
                  ctx.tick && ctx.tick.value === 0
                    ? "rgba(248, 250, 252, 0.45)"
                    : "rgba(148, 163, 184, 0.1)",
              },
            },
          },
        },
      });
    } catch (err) {
      showAlert(err.message);
    }
  }

  function renderTrades(trades) {
    tbody.innerHTML = "";
    renderSummary(trades);

    if (!trades || trades.length === 0) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 9;
      td.className = "empty-cell";
      td.textContent = "No trades logged yet. Add a position above.";
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }

    for (const t of trades) {
      const tr = document.createElement("tr");
      const pnlClass = t.pnl === null ? "" : t.pnl >= 0 ? "pos" : "neg";
      const statusBadge =
        t.status === "OPEN" ? "badge-open" : "badge-otm";

      tr.innerHTML = `
        <td>${t.expiry}</td>
        <td><strong>${t.strike} ${t.option_type}</strong>${t.notes ? `<div class="muted small-text">${t.notes}</div>` : ""}</td>
        <td>${t.side}</td>
        <td class="num">${Number(t.entry_price).toFixed(2)}</td>
        <td class="num">${t.lots} × ${t.lot_size}</td>
        <td class="num">${t.exit_price !== null ? Number(t.exit_price).toFixed(2) : "—"}</td>
        <td><span class="badge ${statusBadge}">${t.status}</span></td>
        <td class="num ${pnlClass}">${fmtCurrency(t.pnl)}</td>
        <td>
          <div class="action-group">
            <button class="btn btn-secondary btn-sm payoff-btn" data-id="${t.id}" type="button">Payoff</button>
            ${t.status === "OPEN" ? `<button class="btn btn-primary btn-sm close-btn" data-id="${t.id}" type="button">Close</button>` : ""}
            <button class="btn btn-danger btn-sm delete-btn" data-id="${t.id}" type="button">Del</button>
          </div>
        </td>
      `;
      tbody.appendChild(tr);
    }

    tbody.querySelectorAll(".payoff-btn").forEach((btn) => {
      btn.addEventListener("click", () => loadPayoff(btn.dataset.id));
    });

    tbody.querySelectorAll(".close-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const raw = window.prompt("Enter exit price (₹):");
        if (raw === null || raw.trim() === "") return;
        const exitPrice = Number(raw);
        if (Number.isNaN(exitPrice) || exitPrice < 0) {
          showAlert("Please enter a valid non-negative exit price.");
          return;
        }
        try {
          const resp = await fetch(`/api/trades/${btn.dataset.id}/close`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ exit_price: exitPrice }),
          });
          if (!resp.ok) throw new Error("Failed to close trade.");
          showAlert("Trade closed.", "info");
          await loadTrades();
        } catch (err) {
          showAlert(err.message);
        }
      });
    });

    tbody.querySelectorAll(".delete-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          const resp = await fetch(`/api/trades/${btn.dataset.id}`, { method: "DELETE" });
          if (!resp.ok) throw new Error("Failed to delete trade.");
          await loadTrades();
        } catch (err) {
          showAlert(err.message);
        }
      });
    });
  }

  async function loadTrades() {
    clearAlert();
    try {
      const resp = await fetch("/api/trades");
      if (!resp.ok) throw new Error("Failed to load trades.");
      const trades = await resp.json();
      renderTrades(trades);
      if (trades.length > 0 && !payoffChart) {
        await loadPayoff(trades[0].id);
      }
    } catch (err) {
      showAlert(err.message);
    }
  }

  tradeForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAlert();
    const fd = new FormData(tradeForm);
    const payload = {
      expiry: fd.get("expiry"),
      strike: Number(fd.get("strike")),
      option_type: fd.get("option_type"),
      side: fd.get("side"),
      entry_price: Number(fd.get("entry_price")),
      lots: Number(fd.get("lots")),
      lot_size: Number(fd.get("lot_size")),
      notes: fd.get("notes") || null,
    };

    try {
      const resp = await fetch("/api/trades", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || "Failed to create trade.");
      }
      const created = await resp.json();
      showAlert("Trade logged.", "info");
      await loadTrades();
      await loadPayoff(created.id);
    } catch (err) {
      showAlert(err.message);
    }
  });

  loadTrades();
})();
