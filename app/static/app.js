(function () {
  "use strict";

  function getMeta(name) {
    var el = document.querySelector('meta[name="' + name + '"]');
    return el ? el.getAttribute("content") : "";
  }

  function csrfToken() {
    return getMeta("csrf-token");
  }

  function userRole() {
    return getMeta("user-role");
  }

  function canReview() {
    var role = userRole();
    return role === "admin" || role === "operator";
  }

  function formatLocalTime(iso) {
    if (!iso) return "—";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    return d.toLocaleString();
  }

  function setText(el, text) {
    if (el) el.textContent = text;
  }

  function announceSR(message) {
    var el = document.getElementById("sr-announcer");
    if (!el || !message) return;
    el.textContent = "";
    setTimeout(function () { el.textContent = message; }, 40);
  }

  function openConfirmDialog(title, message, confirmLabel) {
    var dlg = document.getElementById("confirm-dialog");
    if (!dlg || typeof dlg.showModal !== "function") {
      return Promise.resolve(window.confirm(message));
    }
    return new Promise(function (resolve) {
      var titleEl = document.getElementById("confirm-dialog-title");
      var bodyEl = document.getElementById("confirm-dialog-body");
      var okBtn = document.getElementById("confirm-ok-btn");
      var cancelBtn = document.getElementById("confirm-cancel-btn");
      if (titleEl) titleEl.textContent = title;
      if (bodyEl) bodyEl.textContent = message;
      if (okBtn) okBtn.textContent = confirmLabel || "Confirm";

      function cleanup(result) {
        okBtn.removeEventListener("click", onOk);
        cancelBtn.removeEventListener("click", onCancel);
        dlg.removeEventListener("cancel", onCancel);
        if (dlg.open) dlg.close();
        resolve(result);
      }
      function onOk() { cleanup(true); }
      function onCancel() { cleanup(false); }

      okBtn.addEventListener("click", onOk);
      cancelBtn.addEventListener("click", onCancel);
      dlg.addEventListener("cancel", onCancel);
      dlg.showModal();
    });
  }

  // Highlight active navigation link for accessibility & orientation
  (function markActiveNav() {
    var path = window.location.pathname;
    var links = document.querySelectorAll(".nav-links a");
    links.forEach(function (a) {
      if (a.getAttribute("href") === path) {
        a.classList.add("active");
        a.setAttribute("aria-current", "page");
      }
    });
  })();

  function showBanner(el, message, kind) {
    if (!el) return;
    el.textContent = message;
    el.className = "alert-banner alert-" + (kind || "error");
  }

  function hideBanner(el) {
    if (!el) return;
    el.className = "alert-banner hidden";
    el.textContent = "";
  }

  async function apiFetch(url, options) {
    var opts = options || {};
    opts.headers = Object.assign({}, opts.headers || {});
    if (opts.method && opts.method !== "GET") {
      var token = csrfToken();
      if (token) opts.headers["X-CSRF-Token"] = token;
      if (opts.body && !opts.headers["Content-Type"]) {
        opts.headers["Content-Type"] = "application/json";
      }
    }
    var resp = await fetch(url, opts);
    var data = null;
    var ct = resp.headers.get("Content-Type") || "";
    if (ct.indexOf("application/json") >= 0) {
      data = await resp.json();
    }
    if (!resp.ok) {
      var detail = data && data.detail ? data.detail : "Request failed (" + resp.status + ").";
      var err = new Error(typeof detail === "string" ? detail : "Validation error.");
      err.status = resp.status;
      throw err;
    }
    return data;
  }

  function statePillClass(state) {
    if (state === "ITEM_PRESENT") return "pill pill-ok";
    if (state === "POSSIBLY_ABSENT") return "pill pill-warn";
    if (state === "ALERT") return "pill pill-err";
    return "pill pill-gray";
  }

  function makeCell(text) {
    var td = document.createElement("td");
    td.textContent = text;
    return td;
  }

  function renderAlertsTable(container, items, onSelect, onAction) {
    container.innerHTML = "";
    if (!items || items.length === 0) {
      var p = document.createElement("p");
      p.className = "muted";
      p.textContent = "No alerts recorded yet.";
      container.appendChild(p);
      return;
    }
    var table = document.createElement("table");
    var thead = document.createElement("thead");
    var hrow = document.createElement("tr");
    ["ID", "Source", "Triggered (Local)", "Target", "Message", "State", "Review", "Actions"].forEach(function (h) {
      var th = document.createElement("th");
      th.textContent = h;
      hrow.appendChild(th);
    });
    thead.appendChild(hrow);
    table.appendChild(thead);

    var tbody = document.createElement("tbody");
    items.forEach(function (item) {
      var tr = document.createElement("tr");
      tr.appendChild(makeCell("#" + item.id));

      var srcTd = document.createElement("td");
      var srcSpan = document.createElement("span");
      srcSpan.className = "pill " + (item.is_demo ? "badge-demo" : "badge-real");
      srcSpan.textContent = item.is_demo ? "DEMO" : "REAL";
      srcTd.appendChild(srcSpan);
      tr.appendChild(srcTd);

      tr.appendChild(makeCell(formatLocalTime(item.triggered_at)));
      tr.appendChild(makeCell(item.target_class));
      tr.appendChild(makeCell(item.explanation ? (item.message + " — " + item.explanation) : item.message));

      var stTd = document.createElement("td");
      var stSpan = document.createElement("span");
      stSpan.className = statePillClass(item.state);
      stSpan.textContent = item.state;
      stTd.appendChild(stSpan);
      tr.appendChild(stTd);

      tr.appendChild(makeCell(item.review_status));

      var actTd = document.createElement("td");
      var rowDiv = document.createElement("div");
      rowDiv.className = "btn-row";
      if (onSelect) {
        var detBtn = document.createElement("button");
        detBtn.type = "button";
        detBtn.className = "btn btn-secondary btn-sm";
        detBtn.textContent = "Details";
        detBtn.addEventListener("click", function () { onSelect(item.id); });
        rowDiv.appendChild(detBtn);
      }
      if (onAction && canReview() && item.is_active) {
        [
          ["acknowledge", "Acknowledge", "btn-secondary"],
          ["authorized_pickup", "Authorized Pickup", "btn-primary"],
          ["dismiss", "Dismiss", "btn-warn"]
        ].forEach(function (def) {
          var b = document.createElement("button");
          b.type = "button";
          b.className = "btn " + def[2] + " btn-sm";
          b.textContent = def[1];
          b.addEventListener("click", function () { onAction(item, def[0]); });
          rowDiv.appendChild(b);
        });
      }
      actTd.appendChild(rowDiv);
      tr.appendChild(actTd);
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    container.appendChild(table);
  }

  // Theme toggle (persists in localStorage; respects system preference on first visit)
  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    var toggleBtn = document.getElementById("theme-toggle-btn");
    if (toggleBtn) {
      var isDark = theme === "dark";
      toggleBtn.textContent = isDark ? "Light mode" : "Dark mode";
      toggleBtn.setAttribute("aria-pressed", isDark ? "true" : "false");
    }
  }

  var savedTheme = null;
  try {
    savedTheme = window.localStorage.getItem("ira_theme");
  } catch (_e) {
    savedTheme = null;
  }
  var initialTheme = savedTheme
    ? savedTheme
    : (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  applyTheme(initialTheme);

  var themeBtn = document.getElementById("theme-toggle-btn");
  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      var current = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
      var next = current === "dark" ? "light" : "dark";
      try {
        window.localStorage.setItem("ira_theme", next);
      } catch (_e) {
        // Ignore storage restrictions
      }
      applyTheme(next);
    });
  }

  // Logout (release any active local browser camera tracks before leaving)
  var logoutBtn = document.getElementById("logout-btn");
  if (logoutBtn) {
    logoutBtn.addEventListener("click", async function () {
      if (typeof window.__iraStopLocalCamera === "function") {
        window.__iraStopLocalCamera();
      }
      try {
        await apiFetch("/api/auth/logout", { method: "POST" });
      } finally {
        window.location.href = "/login";
      }
    });
  }

  // Setup page
  var setupForm = document.getElementById("setup-form");
  if (setupForm) {
    setupForm.addEventListener("submit", async function (e) {
      e.preventDefault();
      var errEl = document.getElementById("setup-error");
      hideBanner(errEl);
      try {
        await apiFetch("/api/auth/setup", {
          method: "POST",
          body: JSON.stringify({
            username: document.getElementById("setup-username").value.trim(),
            password: document.getElementById("setup-password").value
          })
        });
        window.location.href = "/";
      } catch (err) {
        showBanner(errEl, err.message, "error");
      }
    });
  }

  // Login page
  var loginForm = document.getElementById("login-form");
  if (loginForm) {
    loginForm.addEventListener("submit", async function (e) {
      e.preventDefault();
      var errEl = document.getElementById("login-error");
      hideBanner(errEl);
      try {
        await apiFetch("/api/auth/login", {
          method: "POST",
          body: JSON.stringify({
            username: document.getElementById("login-username").value.trim(),
            password: document.getElementById("login-password").value
          })
        });
        window.location.href = "/";
      } catch (err) {
        showBanner(errEl, err.message, "error");
      }
    });
  }

  // Dashboard page
  var dashRoot = document.getElementById("dashboard-root");
  if (dashRoot) {
    var lastAnnouncedState = null;
    var lastAnnouncedAlertId = null;

    async function handleReview(item, action) {
      var errEl = document.getElementById("status-error");
      hideBanner(errEl);
      try {
        await apiFetch("/api/alerts/" + item.id + "/review", {
          method: "POST",
          body: JSON.stringify({ action: action, note: "", expected_version: item.version })
        });
        await refreshDashboard();
      } catch (err) {
        showBanner(errEl, err.message, "error");
      }
    }

    async function refreshDashboard() {
      var errEl = document.getElementById("status-error");
      var degEl = document.getElementById("degraded-banner");
      var uncEl = document.getElementById("uncertain-banner");
      try {
        var st = await apiFetch("/api/status");
        window.__iraConfig = st.config;
        hideBanner(errEl);
        if (st.degraded) {
          showBanner(
            degEl,
            "System degraded/offline: " + (st.error_detail || st.camera_status || st.detector_status),
            "warn"
          );
        } else {
          hideBanner(degEl);
        }

        if (st.uncertain && st.uncertainty_reason) {
          showBanner(uncEl, st.uncertainty_reason, "warn");
        } else {
          hideBanner(uncEl);
        }

        if (lastAnnouncedState !== null && st.state !== lastAnnouncedState) {
          announceSR("Monitoring state changed to " + st.state);
        }
        lastAnnouncedState = st.state;
        if (st.active_alert_id && st.active_alert_id !== lastAnnouncedAlertId) {
          announceSR("New alert triggered: Target item absent from monitored area.");
        }
        lastAnnouncedAlertId = st.active_alert_id;

        var camInd = document.getElementById("camera-indicator");
        camInd.className = st.camera_active ? "pill pill-ok" : "pill pill-err";
        camInd.textContent = st.camera_active ? "✓ CAMERA ACTIVE" : "✕ CAMERA OFFLINE";
        setText(document.getElementById("camera-status-text"), st.camera_status);

        var detInd = document.getElementById("detector-indicator");
        detInd.className = st.detector_ready ? "pill pill-ok" : "pill pill-err";
        detInd.textContent = st.detector_ready ? ("✓ READY (" + st.detector_mode + ")") : "✕ UNAVAILABLE";
        setText(document.getElementById("detector-status-text"), st.detector_status);

        // Update top hero status strip with icon + plain language + contextual primary action
        var hero = document.getElementById("hero-status");
        var heroIcon = document.getElementById("hero-icon");
        var heroLabel = document.getElementById("hero-state-label");
        var heroSummary = document.getElementById("hero-summary");
        var heroCam = document.getElementById("hero-cam-chip");
        var heroDet = document.getElementById("hero-det-chip");
        var heroCta = document.getElementById("hero-primary-cta");
        if (hero && heroLabel && heroSummary && heroCta) {
          if (heroCam) {
            heroCam.className = st.camera_active ? "pill pill-ok" : "pill pill-err";
            heroCam.textContent = st.camera_active ? "✓ Camera active" : "✕ Camera offline";
          }
          if (heroDet) {
            heroDet.className = st.detector_ready ? "pill pill-ok" : "pill pill-err";
            heroDet.textContent = st.detector_ready ? ("✓ Detector: " + st.detector_mode) : "✕ Detector unavailable";
          }

          if (st.degraded) {
            hero.className = "card hero-status hero-warn";
            setText(heroIcon, "⚠");
            setText(heroLabel, "Camera or detector needs attention");
            setText(heroSummary, st.error_detail || "Monitoring cannot confirm item presence right now.");
            heroCta.href = userRole() === "admin" ? "/admin" : "/alerts";
            heroCta.textContent = userRole() === "admin" ? "Fix Camera Setup" : "View Alerts";
          } else if (st.state === "ALERT") {
            hero.className = "card hero-status hero-err";
            setText(heroIcon, "!");
            setText(heroLabel, "Target item absent from monitored area");
            setText(heroSummary, "Please review this alert to mark it acknowledged, dismissed, or an authorized pickup.");
            heroCta.href = "/alerts";
            heroCta.textContent = "Review Active Alert";
          } else if (st.uncertain) {
            hero.className = "card hero-status hero-warn";
            setText(heroIcon, "?");
            setText(heroLabel, "Can’t confirm—check camera");
            setText(heroSummary, st.uncertainty_reason || "Confidence is low or the view changed significantly.");
            heroCta.href = userRole() === "admin" ? "/admin" : "/alerts";
            heroCta.textContent = userRole() === "admin" ? "Run Setup Check" : "View Alerts";
          } else if (st.state === "POSSIBLY_ABSENT") {
            hero.className = "card hero-status hero-warn";
            setText(heroIcon, "…");
            setText(heroLabel, "Checking absence delay");
            setText(heroSummary, "Target missed briefly; waiting " + st.config.absence_delay_seconds + " s before alerting.");
            heroCta.href = "/alerts";
            heroCta.textContent = "View Alerts";
          } else if (st.state === "ITEM_PRESENT") {
            hero.className = "card hero-status hero-ok";
            setText(heroIcon, "✓");
            setText(heroLabel, "Target item is present");
            setText(heroSummary, "Watching '" + st.config.target_class + "' inside the marked area. No continuous video is saved.");
            heroCta.href = "/evaluation";
            heroCta.textContent = "View Evaluation";
          } else {
            hero.className = "card hero-status";
            setText(heroIcon, "◎");
            setText(heroLabel, "Waiting to confirm item");
            setText(heroSummary, "Monitoring will begin once '" + st.config.target_class + "' is seen consistently.");
            heroCta.href = userRole() === "admin" ? "/admin" : "/alerts";
            heroCta.textContent = userRole() === "admin" ? "Camera Setup" : "View Alerts";
          }
        }

        setText(document.getElementById("target-class"), st.config.target_class);
        var stateBadge = document.getElementById("state-badge");
        stateBadge.className = statePillClass(st.state);
        stateBadge.textContent = st.uncertain ? (st.state + " — UNCERTAIN") : st.state;
        setText(document.getElementById("absence-elapsed"), st.absence_elapsed_seconds.toFixed(1) + " s");
        setText(document.getElementById("delay-threshold"), st.config.absence_delay_seconds + " s");
        setText(
          document.getElementById("processing-speed"),
          typeof st.processing_ms === "number" ? (st.processing_ms.toFixed(1) + " ms / frame") : "Unavailable"
        );
        setText(document.getElementById("last-frame-time"), formatLocalTime(st.last_frame_at));

        var prevBox = document.getElementById("preview-container");
        var prevPh = document.getElementById("preview-placeholder");
        var prevNote = document.getElementById("preview-privacy-note");
        var prevImg = document.getElementById("preview-image");
        if (st.config.preview_enabled) {
          prevBox.className = "preview-box";
          prevPh.className = "preview-placeholder hidden";
          prevNote.textContent = "Live preview enabled by Admin (no continuous video is stored).";
          prevImg.src = "/api/preview/frame?t=" + Date.now();
        } else {
          prevBox.className = "preview-box hidden";
          prevPh.className = "preview-placeholder";
          prevNote.textContent = "Image previews are turned off by default for privacy.";
        }

        var alerts = await apiFetch("/api/alerts?page=1&page_size=5");
        renderAlertsTable(
          document.getElementById("dashboard-alerts"),
          alerts.items,
          function () { window.location.href = "/alerts"; },
          handleReview
        );
      } catch (err) {
        if (err.status === 401) {
          window.location.href = "/login";
          return;
        }
        showBanner(errEl, err.message, "error");
      }
    }

    var mpBtn = document.getElementById("mock-present-btn");
    var maBtn = document.getElementById("mock-absent-btn");
    if (mpBtn) {
      mpBtn.addEventListener("click", async function () {
        await apiFetch("/api/demo/mock-presence", {
          method: "POST",
          body: JSON.stringify({ present: true })
        });
        await refreshDashboard();
      });
    }
    if (maBtn) {
      maBtn.addEventListener("click", async function () {
        await apiFetch("/api/demo/mock-presence", {
          method: "POST",
          body: JSON.stringify({ present: false })
        });
        await refreshDashboard();
      });
    }

    var mrBtn = document.getElementById("mock-reset-btn");
    if (mrBtn) {
      mrBtn.addEventListener("click", async function () {
        var ok = await openConfirmDialog(
          "Reset demo?",
          "This restores the staged item-present state and clears DEMO alerts only. Real event history will never be erased.",
          "Reset demo"
        );
        if (!ok) return;
        try {
          await apiFetch("/api/demo/reset", { method: "POST" });
          announceSR("Demo reset complete. Item restored to present.");
          await refreshDashboard();
        } catch (err) {
          showBanner(document.getElementById("status-error"), err.message, "error");
        }
      });
    }

    refreshDashboard();
    setInterval(refreshDashboard, 2000);
  }

  // Alerts page
  var alertsRoot = document.getElementById("alerts-root");
  if (alertsRoot) {
    var currentPage = 1;
    var pageSize = 15;

    async function loadAlertDetail(id) {
      var card = document.getElementById("alert-detail-card");
      var box = document.getElementById("alert-detail-content");
      try {
        var detail = await apiFetch("/api/alerts/" + id);
        card.className = "card";
        box.innerHTML = "";
        var info = document.createElement("p");
        info.textContent =
          "Alert #" + detail.id + " [" + (detail.is_demo ? "DEMO" : "REAL") + "] — " + detail.message +
          (detail.explanation ? " " + detail.explanation : "") +
          " (State: " + detail.state + ", Review: " + detail.review_status + ")";
        box.appendChild(info);

        var trace = document.createElement("p");
        trace.className = "small muted";
        trace.textContent =
          "Model: " + (detail.model_name || "Unavailable") +
          " | Version: " + (detail.model_version || "Unavailable") +
          " | Last confirmed present: " + formatLocalTime(detail.last_present_at) +
          " | Possibly absent: " + formatLocalTime(detail.possibly_absent_at) +
          " | Triggered: " + formatLocalTime(detail.triggered_at) +
          " | Returned: " + formatLocalTime(detail.returned_at);
        box.appendChild(trace);

        if (detail.has_snapshot) {
          var img = document.createElement("img");
          img.className = "snapshot-img";
          img.alt = "Event snapshot for alert #" + detail.id;
          img.src = "/api/alerts/" + detail.id + "/snapshot";
          box.appendChild(img);
        }

        var list = document.createElement("ul");
        (detail.events || []).forEach(function (ev) {
          var li = document.createElement("li");
          li.textContent =
            formatLocalTime(ev.created_at) + " — " + ev.event_type +
            " (" + ev.actor_role + "): " + (ev.note || "");
          list.appendChild(li);
        });
        box.appendChild(list);
      } catch (err) {
        showBanner(document.getElementById("alerts-feedback"), err.message, "error");
      }
    }

    async function reviewFromAlerts(item, action) {
      var fb = document.getElementById("alerts-feedback");
      hideBanner(fb);
      try {
        await apiFetch("/api/alerts/" + item.id + "/review", {
          method: "POST",
          body: JSON.stringify({ action: action, note: "", expected_version: item.version })
        });
        await loadAlerts();
      } catch (err) {
        showBanner(fb, err.message, "error");
      }
    }

    async function loadAlerts() {
      var activeOnly = document.getElementById("active-only-filter").checked;
      var data = await apiFetch(
        "/api/alerts?page=" + currentPage + "&page_size=" + pageSize + "&active_only=" + activeOnly
      );
      renderAlertsTable(
        document.getElementById("alerts-table-wrap"),
        data.items,
        loadAlertDetail,
        reviewFromAlerts
      );
      var totalPages = Math.max(1, Math.ceil(data.total / pageSize));
      setText(
        document.getElementById("page-indicator"),
        "Page " + currentPage + " of " + totalPages + " (" + data.total + " total)"
      );
      document.getElementById("prev-page-btn").disabled = currentPage <= 1;
      document.getElementById("next-page-btn").disabled = currentPage >= totalPages;
    }

    document.getElementById("active-only-filter").addEventListener("change", function () {
      currentPage = 1;
      loadAlerts();
    });
    document.getElementById("prev-page-btn").addEventListener("click", function () {
      if (currentPage > 1) {
        currentPage -= 1;
        loadAlerts();
      }
    });
    document.getElementById("next-page-btn").addEventListener("click", function () {
      currentPage += 1;
      loadAlerts();
    });
    loadAlerts();
  }

  // Admin page
  var adminRoot = document.getElementById("admin-root");
  if (adminRoot) {
    var regionCanvas = document.getElementById("region-canvas");
    var regionBgImg = document.getElementById("region-bg-img");
    var regionCtx = regionCanvas ? regionCanvas.getContext("2d") : null;
    var dragging = false;
    var dragStart = { x: 0, y: 0 };

    function clamp(val, min, max) {
      return Math.max(min, Math.min(max, val));
    }

    function drawRegionOverlay() {
      if (!regionCanvas || !regionCtx) return;
      var w = regionCanvas.width;
      var h = regionCanvas.height;
      regionCtx.clearRect(0, 0, w, h);

      var rx = parseFloat(document.getElementById("cfg-region-x").value) || 0;
      var ry = parseFloat(document.getElementById("cfg-region-y").value) || 0;
      var rw = parseFloat(document.getElementById("cfg-region-w").value) || 0.2;
      var rh = parseFloat(document.getElementById("cfg-region-h").value) || 0.2;

      // Subtle guide grid when preview image is hidden
      if (regionBgImg && regionBgImg.classList.contains("hidden")) {
        regionCtx.strokeStyle = "rgba(88, 102, 122, 0.25)";
        regionCtx.lineWidth = 1;
        for (var gx = 64; gx < w; gx += 64) {
          regionCtx.beginPath();
          regionCtx.moveTo(gx, 0);
          regionCtx.lineTo(gx, h);
          regionCtx.stroke();
        }
        for (var gy = 60; gy < h; gy += 60) {
          regionCtx.beginPath();
          regionCtx.moveTo(0, gy);
          regionCtx.lineTo(w, gy);
          regionCtx.stroke();
        }
      }

      regionCtx.fillStyle = "rgba(31, 92, 153, 0.18)";
      regionCtx.strokeStyle = "#1f5c99";
      regionCtx.lineWidth = 3;
      regionCtx.fillRect(rx * w, ry * h, rw * w, rh * h);
      regionCtx.strokeRect(rx * w, ry * h, rw * w, rh * h);
    }

    function pointerToNorm(evt) {
      var rect = regionCanvas.getBoundingClientRect();
      return {
        x: clamp((evt.clientX - rect.left) / rect.width, 0, 1),
        y: clamp((evt.clientY - rect.top) / rect.height, 0, 1)
      };
    }

    if (regionCanvas) {
      regionCanvas.addEventListener("pointerdown", function (evt) {
        dragging = true;
        dragStart = pointerToNorm(evt);
        regionCanvas.setPointerCapture(evt.pointerId);
      });
      regionCanvas.addEventListener("pointermove", function (evt) {
        if (!dragging) return;
        var curr = pointerToNorm(evt);
        var x1 = Math.min(dragStart.x, curr.x);
        var y1 = Math.min(dragStart.y, curr.y);
        var x2 = Math.max(dragStart.x, curr.x);
        var y2 = Math.max(dragStart.y, curr.y);
        var rw = Math.max(0.05, x2 - x1);
        var rh = Math.max(0.05, y2 - y1);
        var rx = clamp(x1, 0, 0.95);
        var ry = clamp(y1, 0, 0.95);
        if (rx + rw > 1) rw = 1 - rx;
        if (ry + rh > 1) rh = 1 - ry;
        document.getElementById("cfg-region-x").value = rx.toFixed(2);
        document.getElementById("cfg-region-y").value = ry.toFixed(2);
        document.getElementById("cfg-region-w").value = rw.toFixed(2);
        document.getElementById("cfg-region-h").value = rh.toFixed(2);
        drawRegionOverlay();
      });
      regionCanvas.addEventListener("pointerup", function () {
        dragging = false;
      });
      regionCanvas.addEventListener("pointercancel", function () {
        dragging = false;
      });
      ["cfg-region-x", "cfg-region-y", "cfg-region-w", "cfg-region-h"].forEach(function (id) {
        var input = document.getElementById(id);
        if (input) input.addEventListener("input", drawRegionOverlay);
      });
    }

    async function loadConfig() {
      var cfg = await apiFetch("/api/admin/config");
      document.getElementById("cfg-camera-label").value = cfg.camera_label;
      document.getElementById("cfg-target-class").value = cfg.target_class;
      document.getElementById("cfg-min-confidence").value = cfg.min_confidence;
      document.getElementById("cfg-confirm-frames").value = cfg.present_confirm_frames;
      document.getElementById("cfg-absence-delay").value = cfg.absence_delay_seconds;
      document.getElementById("cfg-snapshot-retention").value = cfg.snapshot_retention_hours;
      document.getElementById("cfg-alert-retention").value = cfg.alert_retention_days;
      document.getElementById("cfg-model-name").value = cfg.model_name || "";
      document.getElementById("cfg-model-version").value = cfg.model_version || "";
      document.getElementById("cfg-region-x").value = cfg.region_x;
      document.getElementById("cfg-region-y").value = cfg.region_y;
      document.getElementById("cfg-region-w").value = cfg.region_w;
      document.getElementById("cfg-region-h").value = cfg.region_h;
      document.getElementById("cfg-preview-enabled").checked = cfg.preview_enabled;
      document.getElementById("cfg-snapshots-enabled").checked = cfg.snapshots_enabled;
      if (regionBgImg) {
        if (cfg.preview_enabled) {
          regionBgImg.src = "/api/preview/frame?t=" + Date.now();
          regionBgImg.classList.remove("hidden");
        } else {
          regionBgImg.classList.add("hidden");
        }
      }
      drawRegionOverlay();
    }

    document.getElementById("config-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      var msgEl = document.getElementById("config-msg");
      try {
        await apiFetch("/api/admin/config", {
          method: "PUT",
          body: JSON.stringify({
            camera_label: document.getElementById("cfg-camera-label").value.trim(),
            target_class: document.getElementById("cfg-target-class").value.trim(),
            min_confidence: parseFloat(document.getElementById("cfg-min-confidence").value),
            present_confirm_frames: parseInt(document.getElementById("cfg-confirm-frames").value, 10),
            absence_delay_seconds: parseFloat(document.getElementById("cfg-absence-delay").value),
            snapshot_retention_hours: parseInt(document.getElementById("cfg-snapshot-retention").value, 10),
            alert_retention_days: parseInt(document.getElementById("cfg-alert-retention").value, 10),
            model_name: document.getElementById("cfg-model-name").value.trim(),
            model_version: document.getElementById("cfg-model-version").value.trim(),
            region_x: parseFloat(document.getElementById("cfg-region-x").value),
            region_y: parseFloat(document.getElementById("cfg-region-y").value),
            region_w: parseFloat(document.getElementById("cfg-region-w").value),
            region_h: parseFloat(document.getElementById("cfg-region-h").value),
            preview_enabled: document.getElementById("cfg-preview-enabled").checked,
            snapshots_enabled: document.getElementById("cfg-snapshots-enabled").checked
          })
        });
        showBanner(msgEl, "Configuration saved.", "ok");
      } catch (err) {
        showBanner(msgEl, err.message, "error");
      }
    });

    document.getElementById("cleanup-snapshots-btn").addEventListener("click", async function () {
      var msgEl = document.getElementById("config-msg");
      try {
        var res = await apiFetch("/api/admin/snapshots/cleanup", { method: "POST" });
        showBanner(msgEl, "Cleanup complete. Removed " + res.removed + " expired snapshot(s).", "ok");
      } catch (err) {
        showBanner(msgEl, err.message, "error");
      }
    });

    var setupCheckBtn = document.getElementById("setup-check-btn");
    if (setupCheckBtn) {
      setupCheckBtn.addEventListener("click", async function () {
        var box = document.getElementById("setup-check-result");
        box.className = "disclaimer-box";
        box.textContent = "Running pre-monitoring detection check...";
        try {
          var res = await apiFetch("/api/admin/setup-check", { method: "POST" });
          if (!res.ready) {
            box.textContent = "Check failed: " + (res.reason || "Camera or detector unavailable.");
            return;
          }
          var speed = typeof res.avg_processing_ms === "number" ? (res.avg_processing_ms + " ms") : "Unavailable";
          var conf = typeof res.avg_confidence === "number" ? res.avg_confidence.toFixed(2) : "Unavailable";
          box.textContent =
            (res.consistent ? "Consistent detection verified: " : "Inconsistent detection: ") +
            res.frames_detected + "/" + res.frames_checked + " frames matched '" + res.target_class +
            "' (avg confidence: " + conf + ", avg speed: " + speed + ", mode: " + res.detector_mode + "). " +
            res.disclaimer;
        } catch (err) {
          box.textContent = "Setup check error: " + err.message;
        }
      });
    }

    var historyDelBtn = document.getElementById("history-delete-btn");
    if (historyDelBtn) {
      historyDelBtn.addEventListener("click", async function () {
        var scope = document.getElementById("history-delete-scope").value;
        var msgEl = document.getElementById("history-msg");
        var label = scope === "demo" ? "DEMO alerts only" : (scope === "real" ? "REAL event history" : "ALL event history (demo + real)");
        var ok = await openConfirmDialog(
          "Delete event history?",
          "Permanently delete " + label + "? This cannot be undone.",
          "Delete history"
        );
        if (!ok) return;
        try {
          var res = await apiFetch("/api/admin/history/delete", {
            method: "POST",
            body: JSON.stringify({ scope: scope, confirm: true })
          });
          showBanner(msgEl, "Deleted " + res.removed + " record(s) from scope: " + res.scope + ".", "ok");
        } catch (err) {
          showBanner(msgEl, err.message, "error");
        }
      });
    }

    async function loadUsers() {
      var data = await apiFetch("/api/admin/users");
      var wrap = document.getElementById("users-table-wrap");
      wrap.innerHTML = "";
      var table = document.createElement("table");
      var thead = document.createElement("thead");
      var hr = document.createElement("tr");
      ["Username", "Role", "Status", "Actions"].forEach(function (h) {
        var th = document.createElement("th");
        th.textContent = h;
        hr.appendChild(th);
      });
      thead.appendChild(hr);
      table.appendChild(thead);

      var tbody = document.createElement("tbody");
      data.items.forEach(function (u) {
        var tr = document.createElement("tr");
        tr.appendChild(makeCell(u.username));
        tr.appendChild(makeCell(u.role));
        tr.appendChild(makeCell(u.is_active ? "Active" : "Disabled"));

        var td = document.createElement("td");
        var row = document.createElement("div");
        row.className = "btn-row";

        var toggleBtn = document.createElement("button");
        toggleBtn.type = "button";
        toggleBtn.className = "btn btn-secondary btn-sm";
        toggleBtn.textContent = u.is_active ? "Disable" : "Enable";
        toggleBtn.addEventListener("click", async function () {
          var msgEl = document.getElementById("users-msg");
          try {
            await apiFetch("/api/admin/users/" + u.id, {
              method: "PATCH",
              body: JSON.stringify({ is_active: !u.is_active })
            });
            showBanner(msgEl, "Updated user status.", "ok");
            await loadUsers();
          } catch (err) {
            showBanner(msgEl, err.message, "error");
          }
        });
        row.appendChild(toggleBtn);

        var delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn btn-danger btn-sm";
        delBtn.textContent = "Delete";
        delBtn.addEventListener("click", async function () {
          var msgEl = document.getElementById("users-msg");
          try {
            await apiFetch("/api/admin/users/" + u.id, { method: "DELETE" });
            showBanner(msgEl, "Deleted user.", "ok");
            await loadUsers();
          } catch (err) {
            showBanner(msgEl, err.message, "error");
          }
        });
        row.appendChild(delBtn);

        td.appendChild(row);
        tr.appendChild(td);
        tbody.appendChild(tr);
      });
      table.appendChild(tbody);
      wrap.appendChild(table);
    }

    document.getElementById("create-user-form").addEventListener("submit", async function (e) {
      e.preventDefault();
      var msgEl = document.getElementById("users-msg");
      try {
        await apiFetch("/api/admin/users", {
          method: "POST",
          body: JSON.stringify({
            username: document.getElementById("new-username").value.trim(),
            password: document.getElementById("new-password").value,
            role: document.getElementById("new-role").value
          })
        });
        document.getElementById("new-username").value = "";
        document.getElementById("new-password").value = "";
        showBanner(msgEl, "User created.", "ok");
        await loadUsers();
      } catch (err) {
        showBanner(msgEl, err.message, "error");
      }
    });

    loadConfig();
    loadUsers();
  }

  // Evaluation page
  var evalRoot = document.getElementById("evaluation-root");
  if (evalRoot) {
    function fmtMetric(val) {
      return typeof val === "number" ? (val * 100).toFixed(1) + "%" : "Unavailable";
    }

    function fmtMs(val) {
      return typeof val === "number" ? val.toFixed(1) + " ms" : "Unavailable";
    }

    function makeTile(label, value) {
      var div = document.createElement("div");
      div.className = "metric-tile";
      var l = document.createElement("div");
      l.className = "metric-label";
      l.textContent = label;
      var v = document.createElement("div");
      v.className = "metric-value";
      v.textContent = value;
      div.appendChild(l);
      div.appendChild(v);
      return div;
    }

    function renderKVTable(title, obj) {
      var wrap = document.createElement("div");
      var h = document.createElement("h3");
      h.textContent = title;
      wrap.appendChild(h);
      var table = document.createElement("table");
      var tbody = document.createElement("tbody");
      var keys = Object.keys(obj || {});
      if (keys.length === 0) {
        var tr = document.createElement("tr");
        tr.appendChild(makeCell("Not evaluated yet"));
        tbody.appendChild(tr);
      } else {
        keys.forEach(function (k) {
          var tr = document.createElement("tr");
          tr.appendChild(makeCell(k.replace(/_/g, " ")));
          var val = obj[k];
          var txt = val && typeof val === "object" ? (val.result || JSON.stringify(val)) : String(val || "Unavailable");
          tr.appendChild(makeCell(txt));
          tbody.appendChild(tr);
        });
      }
      table.appendChild(tbody);
      wrap.appendChild(table);
      return wrap;
    }

    async function loadEvaluations() {
      var container = document.getElementById("eval-list");
      var data = await apiFetch("/api/evaluations");
      container.innerHTML = "";
      if (!data.items || data.items.length === 0) {
        var empty = document.createElement("div");
        empty.className = "disclaimer-box";
        empty.textContent =
          "Not evaluated yet. No trained model evaluation results have been recorded. " +
          "To evaluate a real detector without fabricating metrics, label a held-out test set, " +
          "run ml/evaluate_detector.py, and record the resulting JSON metrics here (Admin only).";
        container.appendChild(empty);
        return;
      }

      data.items.forEach(function (ev) {
        var card = document.createElement("div");
        card.className = "card";
        var h = document.createElement("h2");
        h.textContent = ev.model_name + " (" + ev.model_version + ")";
        card.appendChild(h);

        var meta = document.createElement("p");
        meta.className = "small muted";
        meta.textContent =
          "Test set: " + ev.dataset_name + " v" + ev.dataset_version +
          " | Evaluated: " + formatLocalTime(ev.evaluated_at);
        card.appendChild(meta);

        var grid = document.createElement("div");
        grid.className = "metric-grid";
        grid.appendChild(makeTile("Precision", fmtMetric(ev.precision)));
        grid.appendChild(makeTile("Recall", fmtMetric(ev.recall)));
        grid.appendChild(makeTile("False-alert rate", fmtMetric(ev.false_alert_rate)));
        grid.appendChild(makeTile("Missed-detection rate", fmtMetric(ev.missed_detection_rate)));
        grid.appendChild(makeTile("Processing speed", fmtMs(ev.processing_ms)));
        card.appendChild(grid);

        card.appendChild(renderKVTable("By Lighting Condition", ev.lighting_metrics));
        card.appendChild(renderKVTable("Staged Test Scenarios", ev.scenario_metrics));

        if (ev.notes) {
          var n = document.createElement("p");
          n.className = "small muted";
          n.textContent = "Notes: " + ev.notes;
          card.appendChild(n);
        }
        container.appendChild(card);
      });
    }

    var evalForm = document.getElementById("eval-create-form");
    if (evalForm) {
      evalForm.addEventListener("submit", async function (e) {
        e.preventDefault();
        var fb = document.getElementById("eval-feedback");
        function optNum(id) {
          var raw = document.getElementById(id).value.trim();
          return raw === "" ? null : parseFloat(raw);
        }
        function optText(id) {
          return document.getElementById(id).value.trim() || "Unavailable";
        }
        try {
          await apiFetch("/api/admin/evaluations", {
            method: "POST",
            body: JSON.stringify({
              model_name: document.getElementById("ev-model-name").value.trim(),
              model_version: document.getElementById("ev-model-version").value.trim(),
              dataset_name: document.getElementById("ev-dataset-name").value.trim(),
              dataset_version: document.getElementById("ev-dataset-version").value.trim(),
              precision: optNum("ev-precision"),
              recall: optNum("ev-recall"),
              false_alert_rate: optNum("ev-false-alert"),
              missed_detection_rate: optNum("ev-missed-det"),
              processing_ms: optNum("ev-proc-ms"),
              notes: document.getElementById("ev-notes").value.trim(),
              lighting_metrics: {
                bright: { result: optText("ev-light-bright") },
                dim: { result: optText("ev-light-dim") },
                changed_background: { result: optText("ev-light-bg") }
              },
              scenario_metrics: {
                brief_miss: { result: optText("ev-sc-brief") },
                partial_occlusion: { result: optText("ev-sc-occlusion") },
                item_returned: { result: optText("ev-sc-return") },
                actual_removal: { result: optText("ev-sc-removal") },
                different_object: { result: optText("ev-sc-other") }
              }
            })
          });
          showBanner(fb, "Evaluation report saved.", "ok");
          evalForm.reset();
          await loadEvaluations();
        } catch (err) {
          showBanner(fb, err.message, "error");
        }
      });
    }

    loadEvaluations();
  }
})();
