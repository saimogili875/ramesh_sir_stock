(() => {
  const tokenForm = document.getElementById("analytics-token-form");
  const tokenInput = document.getElementById("analytics-token-input");
  const saveBtn = document.getElementById("save-token-btn");
  const clearBtn = document.getElementById("clear-token-btn");
  const testBtn = document.getElementById("test-conn-btn");
  const testResults = document.getElementById("test-results");
  const alertBanner = document.getElementById("alert-banner");
  const modeEl = document.getElementById("settings-mode");
  const modeBadge = document.getElementById("settings-mode-badge");
  const maskedEl = document.getElementById("settings-masked");

  function showAlert(message, kind = "error") {
    alertBanner.textContent = message;
    alertBanner.className = `alert ${kind === "info" ? "alert-info" : "alert-error"}`;
  }

  function clearAlert() {
    alertBanner.textContent = "";
    alertBanner.className = "alert hidden";
  }

  tokenForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearAlert();
    const raw = tokenInput.value.trim();
    if (!raw) return;
    saveBtn.disabled = true;
    saveBtn.textContent = "Saving…";
    try {
      const resp = await fetch("/api/settings/analytics-token", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: raw }),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || "Failed to save token.");
      tokenInput.value = "";
      maskedEl.textContent = data.masked;
      modeEl.textContent = data.mode;
      modeBadge.textContent = `Mode: ${data.mode}`;
      modeBadge.className = "badge badge-open";
      showAlert(`Analytics Token saved (${data.masked}).`, "info");
    } catch (err) {
      showAlert(err.message);
    } finally {
      saveBtn.disabled = false;
      saveBtn.textContent = "Save Encrypted Token";
    }
  });

  clearBtn.addEventListener("click", async () => {
    clearAlert();
    clearBtn.disabled = true;
    try {
      const resp = await fetch("/api/settings/analytics-token", { method: "DELETE" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || "Failed to clear token.");
      maskedEl.textContent = "Not set";
      modeEl.textContent = data.mode;
      modeBadge.textContent = `Mode: ${data.mode}`;
      showAlert("Analytics Token cleared.", "info");
    } catch (err) {
      showAlert(err.message);
    } finally {
      clearBtn.disabled = false;
    }
  });

  testBtn.addEventListener("click", async () => {
    clearAlert();
    testBtn.disabled = true;
    testBtn.textContent = "Testing…";
    testResults.textContent = "Probing Upstox LTP, Option Chain, and Margin APIs…";
    try {
      const resp = await fetch("/api/settings/test-connection", { method: "POST" });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.detail || "Connection test failed.");

      testResults.textContent = "";
      const summary = document.createElement("div");
      summary.textContent = data.ok
        ? `Connected (${data.mode}). Allowed: ${(data.allowed_list || []).join(", ") || "none"}`
        : `Connection failed (${data.mode}): ${data.error || data.ltp?.error || "Unauthorized"}`;
      testResults.appendChild(summary);

      for (const [label, key] of [
        ["LTP", "ltp"],
        ["Option Chain", "option_chain"],
        ["Margin", "margin"],
      ]) {
        const item = data[key] || {};
        const line = document.createElement("div");
        line.textContent = `${label}: ${item.allowed ? "Allowed" : `Blocked (${item.error || "failed"})`}`;
        testResults.appendChild(line);
      }
    } catch (err) {
      testResults.textContent = err.message;
      showAlert(err.message);
    } finally {
      testBtn.disabled = false;
      testBtn.textContent = "Test connection";
    }
  });
})();
