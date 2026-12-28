(function () {
  "use strict";

  /**
   * Replaceable browser-local region frame-comparison detector prototype.
   * Frames stay strictly inside browser memory; zero video or images are uploaded.
   *
   * Limitations: Detects visual pixel change inside the marked region relative to
   * a captured baseline reference frame. Shadows, lighting shifts, reflections,
   * or occlusion can trigger false changes. It does not identify objects or intent.
   */
  function RegionComparisonDetector(options) {
    this.diffThreshold = (options && options.diffThreshold) || 26;
    this.baseline = null;
  }

  RegionComparisonDetector.prototype.captureBaseline = function (imageData) {
    this.baseline = new Uint8ClampedArray(imageData.data);
  };

  RegionComparisonDetector.prototype.clearBaseline = function () {
    this.baseline = null;
  };

  RegionComparisonDetector.prototype.isItemPresent = function (imageData) {
    if (!this.baseline || this.baseline.length !== imageData.data.length) {
      return { present: false, diffScore: 0, ready: false };
    }
    var cur = imageData.data;
    var base = this.baseline;
    var total = 0;
    var count = 0;
    // Sample every 4th pixel for smooth local performance
    for (var i = 0; i < cur.length; i += 16) {
      var dr = Math.abs(cur[i] - base[i]);
      var dg = Math.abs(cur[i + 1] - base[i + 1]);
      var db = Math.abs(cur[i + 2] - base[i + 2]);
      total += (dr + dg + db) / 3;
      count += 1;
    }
    var meanDiff = count > 0 ? total / count : 0;
    return {
      present: meanDiff < this.diffThreshold,
      diffScore: Math.round(meanDiff * 10) / 10,
      ready: true
    };
  };

  window.RegionComparisonDetector = RegionComparisonDetector;

  var camPanel = document.getElementById("browser-camera-panel");
  if (!camPanel) return;

  var modeDemoBtn = document.getElementById("mode-demo-btn");
  var modeCamBtn = document.getElementById("mode-camera-btn");
  var demoPanel = document.getElementById("demo-mode-panel");
  var startBtn = document.getElementById("bcam-start-btn");
  var baselineBtn = document.getElementById("bcam-baseline-btn");
  var stopBtn = document.getElementById("bcam-stop-btn");
  var videoEl = document.getElementById("bcam-video");
  var canvasEl = document.getElementById("bcam-canvas");
  var ctx = canvasEl ? canvasEl.getContext("2d", { willReadFrequently: true }) : null;
  var statusEl = document.getElementById("bcam-status");
  var stateEl = document.getElementById("bcam-state");
  var diffEl = document.getElementById("bcam-diff");
  var errEl = document.getElementById("bcam-error");
  var activeBadge = document.getElementById("bcam-active-badge");

  var stream = null;
  var timer = null;
  var detector = new RegionComparisonDetector({ diffThreshold: 26 });
  var localState = "WAITING";
  var confirmCount = 0;
  var absenceStartMs = null;
  var activeEpisodeKey = null;

  function csrfToken() {
    var el = document.querySelector('meta[name="csrf-token"]');
    return el ? el.getAttribute("content") : "";
  }

  function showErr(msg) {
    if (!errEl) return;
    errEl.textContent = msg;
    errEl.className = "alert-banner alert-error";
  }

  function clearErr() {
    if (!errEl) return;
    errEl.textContent = "";
    errEl.className = "alert-banner hidden";
  }

  function setStatus(text) {
    if (statusEl) statusEl.textContent = text;
  }

  function setStateBadge(state) {
    localState = state;
    if (!stateEl) return;
    stateEl.textContent = state;
    if (state === "ITEM_PRESENT") stateEl.className = "pill pill-ok";
    else if (state === "POSSIBLY_ABSENT") stateEl.className = "pill pill-warn";
    else if (state === "ALERT") stateEl.className = "pill pill-err";
    else stateEl.className = "pill pill-gray";
  }

  function getConfiguredRegion() {
    var cfg = window.__iraConfig || {
      region_x: 0.25,
      region_y: 0.25,
      region_w: 0.5,
      region_h: 0.5,
      absence_delay_seconds: 5,
      present_confirm_frames: 2
    };
    return cfg;
  }

  async function postLocalEvent(eventType, episodeKey) {
    var token = csrfToken();
    try {
      await fetch("/api/alerts/local-event", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": token
        },
        body: JSON.stringify({ event_type: eventType, episode_key: episodeKey })
      });
    } catch (_e) {
      showErr("Could not record alert metadata on server. Check connection.");
    }
  }

  function stopCamera() {
    if (timer) {
      clearInterval(timer);
      timer = null;
    }
    if (stream) {
      stream.getTracks().forEach(function (t) { t.stop(); });
      stream = null;
    }
    if (videoEl) videoEl.srcObject = null;
    detector.clearBaseline();
    confirmCount = 0;
    absenceStartMs = null;
    activeEpisodeKey = null;
    if (activeBadge) {
      activeBadge.className = "pill pill-gray";
      activeBadge.textContent = "BROWSER CAMERA OFF";
    }
    if (startBtn) startBtn.disabled = false;
    if (baselineBtn) baselineBtn.disabled = true;
    if (stopBtn) stopBtn.disabled = true;
    setStateBadge("WAITING");
    setStatus("Browser camera stopped. No video was uploaded or saved.");
  }

  function drawAndAnalyze() {
    if (!stream || !videoEl || !canvasEl || !ctx || videoEl.readyState < 2) return;
    var cfg = getConfiguredRegion();
    var w = canvasEl.width;
    var h = canvasEl.height;
    ctx.drawImage(videoEl, 0, 0, w, h);

    var rx = Math.round(cfg.region_x * w);
    var ry = Math.round(cfg.region_y * h);
    var rw = Math.max(16, Math.round(cfg.region_w * w));
    var rh = Math.max(16, Math.round(cfg.region_h * h));

    var regionData = ctx.getImageData(rx, ry, Math.min(rw, w - rx), Math.min(rh, h - ry));
    var res = detector.isItemPresent(regionData);

    if (res.ready) {
      if (diffEl) diffEl.textContent = res.diffScore.toFixed(1) + " / " + detector.diffThreshold;
      var neededFrames = Math.max(1, cfg.present_confirm_frames || 2);
      var delayMs = Math.max(1, cfg.absence_delay_seconds || 5) * 1000;

      if (res.present) {
        confirmCount += 1;
        absenceStartMs = null;
        if (localState === "ALERT" && confirmCount >= neededFrames) {
          var prevKey = activeEpisodeKey || ("ep-" + Date.now());
          activeEpisodeKey = null;
          setStateBadge("ITEM_PRESENT");
          postLocalEvent("return", prevKey);
        } else if (confirmCount >= neededFrames || localState === "POSSIBLY_ABSENT") {
          setStateBadge("ITEM_PRESENT");
        }
      } else {
        confirmCount = 0;
        if (localState === "ITEM_PRESENT") {
          absenceStartMs = Date.now();
          setStateBadge("POSSIBLY_ABSENT");
        } else if (localState === "POSSIBLY_ABSENT") {
          var elapsed = Date.now() - (absenceStartMs || Date.now());
          if (elapsed >= delayMs) {
            setStateBadge("ALERT");
            if (!activeEpisodeKey) {
              activeEpisodeKey = "bcam-" + Date.now();
              postLocalEvent("trigger", activeEpisodeKey);
            }
          }
        }
      }
    }

    var strokeColor = "#58667a";
    if (localState === "ITEM_PRESENT") strokeColor = "#1b6b3a";
    else if (localState === "POSSIBLY_ABSENT") strokeColor = "#b46900";
    else if (localState === "ALERT") strokeColor = "#9c2020";

    ctx.strokeStyle = strokeColor;
    ctx.lineWidth = 3;
    ctx.strokeRect(rx, ry, rw, rh);
    ctx.fillStyle = strokeColor;
    ctx.fillRect(rx, Math.max(0, ry - 22), Math.min(w - rx, 250), 22);
    ctx.fillStyle = "#ffffff";
    ctx.font = "12px sans-serif";
    ctx.fillText("MONITORED AREA | " + localState, rx + 6, Math.max(15, ry - 6));
  }

  if (modeDemoBtn && modeCamBtn) {
    modeDemoBtn.addEventListener("click", function () {
      stopCamera();
      modeDemoBtn.className = "btn btn-primary btn-sm";
      modeCamBtn.className = "btn btn-secondary btn-sm";
      if (demoPanel) demoPanel.classList.remove("hidden");
      camPanel.classList.add("hidden");
    });
    modeCamBtn.addEventListener("click", function () {
      modeCamBtn.className = "btn btn-primary btn-sm";
      modeDemoBtn.className = "btn btn-secondary btn-sm";
      if (demoPanel) demoPanel.classList.add("hidden");
      camPanel.classList.remove("hidden");
    });
  }

  if (startBtn) {
    startBtn.addEventListener("click", async function () {
      clearErr();
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        showErr("This browser does not support local camera access. Use Demo Mode instead.");
        return;
      }
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
        var vTracks = stream.getVideoTracks();
        if (!vTracks || vTracks.length === 0) {
          showErr("No video track received from camera device. Use Demo Mode instead.");
          stopCamera();
          return;
        }
        vTracks[0].addEventListener("ended", function () {
          stopCamera();
          showErr("Camera disconnected unexpectedly. Monitoring stopped — reconnect or switch to Demo Mode.");
        });
        videoEl.srcObject = stream;
        await videoEl.play();
        if (activeBadge) {
          activeBadge.className = "pill pill-ok";
          activeBadge.textContent = "CAMERA ACTIVE (LOCAL)";
        }
        startBtn.disabled = true;
        baselineBtn.disabled = false;
        stopBtn.disabled = false;
        setStateBadge("WAITING");
        setStatus("Camera active locally. Place the staged object in the marked box, then click Capture Baseline.");
        timer = setInterval(drawAndAnalyze, 250);
      } catch (err) {
        var name = err && err.name ? err.name : "";
        if (name === "NotAllowedError" || name === "PermissionDeniedError") {
          showErr("Camera permission denied. Allow camera access in your browser or use Demo Mode.");
        } else if (name === "NotFoundError" || name === "DevicesNotFoundError") {
          showErr("No camera device found on this system. Use Demo Mode instead.");
        } else if (name === "NotReadableError" || name === "TrackStartError") {
          showErr("Camera is already in use by another app. Close it and retry.");
        } else {
          showErr("Unable to open local camera. Check permissions or use Demo Mode.");
        }
        stopCamera();
      }
    });
  }

  if (baselineBtn) {
    baselineBtn.addEventListener("click", function () {
      if (!stream || !canvasEl || !ctx) return;
      clearErr();
      var cfg = getConfiguredRegion();
      var w = canvasEl.width;
      var h = canvasEl.height;
      ctx.drawImage(videoEl, 0, 0, w, h);
      var rx = Math.round(cfg.region_x * w);
      var ry = Math.round(cfg.region_y * h);
      var rw = Math.max(16, Math.round(cfg.region_w * w));
      var rh = Math.max(16, Math.round(cfg.region_h * h));
      detector.captureBaseline(ctx.getImageData(rx, ry, Math.min(rw, w - rx), Math.min(rh, h - ry)));
      confirmCount = cfg.present_confirm_frames || 2;
      absenceStartMs = null;
      activeEpisodeKey = null;
      setStateBadge("ITEM_PRESENT");
      setStatus("Baseline captured locally in browser memory. Monitoring marked region for visual absence.");
    });
  }

  if (stopBtn) {
    stopBtn.addEventListener("click", stopCamera);
  }

  window.__iraStopLocalCamera = stopCamera;
  window.addEventListener("beforeunload", stopCamera);
  window.addEventListener("pagehide", stopCamera);

  // Brief miss simulator for Demo Mode
  var briefMissBtn = document.getElementById("mock-brief-miss-btn");
  if (briefMissBtn) {
    briefMissBtn.addEventListener("click", async function () {
      var token = csrfToken();
      briefMissBtn.disabled = true;
      try {
        await fetch("/api/demo/mock-presence", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-CSRF-Token": token },
          body: JSON.stringify({ present: false })
        });
        setTimeout(async function () {
          try {
            await fetch("/api/demo/mock-presence", {
              method: "POST",
              headers: { "Content-Type": "application/json", "X-CSRF-Token": token },
              body: JSON.stringify({ present: true })
            });
          } finally {
            briefMissBtn.disabled = false;
          }
        }, 1200);
      } catch (_e) {
        briefMissBtn.disabled = false;
      }
    });
  }
})();
