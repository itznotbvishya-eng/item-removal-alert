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
    ["ID", "Triggered (Local)", "Target", "Message", "State", "Review", "Actions"].forEach(function (h) {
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
      tr.appendChild(makeCell(formatLocalTime(item.triggered_at)));
      tr.appendChild(makeCell(item.target_class));
      tr.appendChild(makeCell(item.message));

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

  // Logout
  var logoutBtn = document.getElementById("logout-btn");
  if (logoutBtn) {
    logoutBtn.addEventListener("click", async function () {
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
      try {
        var st = await apiFetch("/api/status");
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

        var camInd = document.getElementById("camera-indicator");
        camInd.className = st.camera_active ? "pill pill-ok" : "pill pill-err";
        camInd.textContent = st.camera_active ? "CAMERA ACTIVE" : "CAMERA OFFLINE";
        setText(document.getElementById("camera-status-text"), st.camera_status);

        var detInd = document.getElementById("detector-indicator");
        detInd.className = st.detector_ready ? "pill pill-ok" : "pill pill-err";
        detInd.textContent = st.detector_ready ? ("READY (" + st.detector_mode + ")") : "UNAVAILABLE";
        setText(document.getElementById("detector-status-text"), st.detector_status);

        setText(document.getElementById("target-class"), st.config.target_class);
        var stateBadge = document.getElementById("state-badge");
        stateBadge.className = statePillClass(st.state);
        stateBadge.textContent = st.state;
        setText(document.getElementById("absence-elapsed"), st.absence_elapsed_seconds.toFixed(1) + " s");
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
          "Alert #" + detail.id + " — " + detail.message +
          " (State: " + detail.state + ", Review: " + detail.review_status +
          ", Triggered: " + formatLocalTime(detail.triggered_at) +
          ", Returned: " + formatLocalTime(detail.returned_at) + ")";
        box.appendChild(info);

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
    async function loadConfig() {
      var cfg = await apiFetch("/api/admin/config");
      document.getElementById("cfg-camera-label").value = cfg.camera_label;
      document.getElementById("cfg-target-class").value = cfg.target_class;
      document.getElementById("cfg-min-confidence").value = cfg.min_confidence;
      document.getElementById("cfg-confirm-frames").value = cfg.present_confirm_frames;
      document.getElementById("cfg-absence-delay").value = cfg.absence_delay_seconds;
      document.getElementById("cfg-snapshot-retention").value = cfg.snapshot_retention_hours;
      document.getElementById("cfg-alert-retention").value = cfg.alert_retention_days;
      document.getElementById("cfg-region-x").value = cfg.region_x;
      document.getElementById("cfg-region-y").value = cfg.region_y;
      document.getElementById("cfg-region-w").value = cfg.region_w;
      document.getElementById("cfg-region-h").value = cfg.region_h;
      document.getElementById("cfg-preview-enabled").checked = cfg.preview_enabled;
      document.getElementById("cfg-snapshots-enabled").checked = cfg.snapshots_enabled;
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
})();
