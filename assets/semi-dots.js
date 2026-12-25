(function () {
  const canvas = document.getElementById("hero-ai-dots") || document.getElementById("hero-globe");
  if (!canvas || !canvas.getContext) return;
  const ctx = canvas.getContext("2d");

  const SAMPLE_W = 400;
  const SAMPLE_H = 260;
  const offCanvas = document.createElement("canvas");
  offCanvas.width = SAMPLE_W;
  offCanvas.height = SAMPLE_H;
  const offCtx = offCanvas.getContext("2d", { willReadFrequently: true });

  const POOL_SIZE = 3400;

  function seededShuffle(arr) {
    let seed = 421337;
    for (let i = arr.length - 1; i > 0; i--) {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      const j = seed % (i + 1);
      const tmp = arr[i];
      arr[i] = arr[j];
      arr[j] = tmp;
    }
    return arr;
  }

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  const PALETTES = {
    "전체": {
      dark: [[96, 165, 250], [45, 212, 191]],
      light: [[37, 99, 235], [15, 118, 110]]
    },
    "NVIDIA": {
      dark: [[163, 230, 53], [74, 222, 128]],
      light: [[77, 124, 15], [21, 128, 61]]
    },
    "AMD": {
      dark: [[248, 113, 113], [251, 146, 60]],
      light: [[185, 28, 28], [220, 38, 38]]
    },
    "Broadcom": {
      dark: [[248, 113, 113], [244, 63, 94]],
      light: [[204, 9, 47], [190, 18, 60]]
    },
    "Qualcomm": {
      dark: [[96, 165, 250], [56, 189, 248]],
      light: [[50, 83, 220], [2, 132, 199]]
    },
    "Arm": {
      dark: [[56, 189, 248], [34, 211, 238]],
      light: [[0, 145, 189], [2, 132, 199]]
    },
    "TSMC": {
      dark: [[248, 113, 113], [226, 232, 240]],
      light: [[185, 28, 28], [51, 65, 85]]
    },
    "Intel": {
      dark: [[56, 189, 248], [96, 165, 250]],
      light: [[0, 104, 181], [2, 132, 199]]
    },
    "삼성전자": {
      dark: [[96, 165, 250], [129, 140, 248]],
      light: [[20, 40, 160], [37, 99, 235]]
    },
    "SMIC": {
      dark: [[248, 113, 113], [251, 191, 36]],
      light: [[194, 65, 12], [185, 28, 28]]
    },
    "SK하이닉스": {
      dark: [[251, 146, 60], [248, 113, 113]],
      light: [[234, 88, 12], [220, 38, 38]]
    },
    "Micron": {
      dark: [[56, 189, 248], [167, 139, 250]],
      light: [[0, 119, 200], [79, 70, 229]]
    },
    "CXMT": {
      dark: [[52, 211, 153], [56, 189, 248]],
      light: [[5, 150, 105], [2, 132, 199]]
    },
    "Texas Instruments": {
      dark: [[248, 113, 113], [251, 113, 133]],
      light: [[204, 0, 0], [190, 18, 60]]
    },
    "ASML": {
      dark: [[96, 165, 250], [147, 197, 253]],
      light: [[15, 35, 140], [37, 99, 235]]
    },
    "Applied Materials": {
      dark: [[56, 189, 248], [125, 211, 252]],
      light: [[0, 142, 204], [3, 105, 161]]
    },
    "Lam Research": {
      dark: [[45, 212, 191], [96, 165, 250]],
      light: [[0, 122, 145], [15, 118, 110]]
    },
    "Tokyo Electron": {
      dark: [[96, 165, 250], [192, 132, 252]],
      light: [[29, 78, 216], [109, 40, 217]]
    }
  };

  const LOGO_FILES = {
    "NVIDIA": "assets/logos/nvidia.png?v=20261224",
    "AMD": "assets/logos/amd.png?v=20261224",
    "Broadcom": "assets/logos/broadcom.png?v=20261224",
    "Qualcomm": "assets/logos/qualcomm.png?v=20261224",
    "Arm": "assets/logos/arm.png?v=20261224",
    "TSMC": "assets/logos/tsmc.png?v=20261224",
    "Intel": "assets/logos/intel.png?v=20261224",
    "삼성전자": "assets/logos/samsung.png?v=20261224",
    "SMIC": "assets/logos/smic.png?v=20261224",
    "SK하이닉스": "assets/logos/skhynix.png?v=20261224",
    "Micron": "assets/logos/micron.png?v=20261224",
    "CXMT": "assets/logos/cxmt.png?v=20261224",
    "Texas Instruments": "assets/logos/ti.png?v=20261224",
    "ASML": "assets/logos/asml.png?v=20261224",
    "Applied Materials": "assets/logos/amat.png?v=20261224",
    "Lam Research": "assets/logos/lam.png?v=20261224",
    "Tokyo Electron": "assets/logos/tel.png?v=20261224"
  };

  function sampleOffscreenPixels(minAlpha) {
    const data = offCtx.getImageData(0, 0, SAMPLE_W, SAMPLE_H).data;
    const pts = [];
    const step = 2;
    for (let y = 0; y < SAMPLE_H; y += step) {
      for (let x = 0; x < SAMPLE_W; x += step) {
        const a = data[(y * SAMPLE_W + x) * 4 + 3];
        if (a > minAlpha) {
          pts.push({
            nx: (x - SAMPLE_W * 0.5) / (SAMPLE_W * 0.5),
            ny: (y - SAMPLE_H * 0.5) / (SAMPLE_H * 0.5)
          });
        }
      }
    }
    if (!pts.length) {
      return [{ nx: 0, ny: 0 }];
    }
    seededShuffle(pts);
    return pts;
  }

  function renderChipEmblem() {
    const w = SAMPLE_W;
    const h = SAMPLE_H;
    const cx = w * 0.5;
    const cy = h * 0.5;
    offCtx.clearRect(0, 0, w, h);
    offCtx.fillStyle = "#ffffff";
    offCtx.strokeStyle = "#ffffff";
    offCtx.lineCap = "round";
    offCtx.lineJoin = "round";

    // Outer IC package frame
    const s = 132;
    offCtx.lineWidth = 10;
    offCtx.strokeRect(cx - s * 0.5, cy - s * 0.5, s, s);

    // Pins on all four sides
    offCtx.lineWidth = 7;
    const pinCount = 6;
    const pinGap = (s - 28) / (pinCount - 1);
    for (let i = 0; i < pinCount; i++) {
      const offset = -s * 0.5 + 14 + i * pinGap;
      offCtx.beginPath();
      offCtx.moveTo(cx + offset, cy - s * 0.5);
      offCtx.lineTo(cx + offset, cy - s * 0.5 - 26);
      offCtx.moveTo(cx + offset, cy + s * 0.5);
      offCtx.lineTo(cx + offset, cy + s * 0.5 + 26);
      offCtx.moveTo(cx - s * 0.5, cy + offset);
      offCtx.lineTo(cx - s * 0.5 - 26, cy + offset);
      offCtx.moveTo(cx + s * 0.5, cy + offset);
      offCtx.lineTo(cx + s * 0.5 + 26, cy + offset);
      offCtx.stroke();
    }

    // Inner silicon die with wafer grid lines
    const inner = 72;
    offCtx.fillRect(cx - inner * 0.5, cy - inner * 0.5, inner, inner);
    offCtx.globalCompositeOperation = "destination-out";
    offCtx.lineWidth = 5;
    offCtx.beginPath();
    offCtx.moveTo(cx - inner * 0.5, cy - 12);
    offCtx.lineTo(cx + inner * 0.5, cy - 12);
    offCtx.moveTo(cx - inner * 0.5, cy + 12);
    offCtx.lineTo(cx + inner * 0.5, cy + 12);
    offCtx.moveTo(cx - 12, cy - inner * 0.5);
    offCtx.lineTo(cx - 12, cy + inner * 0.5);
    offCtx.moveTo(cx + 12, cy - inner * 0.5);
    offCtx.lineTo(cx + 12, cy + inner * 0.5);
    offCtx.stroke();
    offCtx.globalCompositeOperation = "source-over";
  }

  const targetCache = {};
  const loadingState = {};
  let currentLab = "전체";

  function getDefaultTargets() {
    if (!targetCache["전체"]) {
      renderChipEmblem();
      targetCache["전체"] = sampleOffscreenPixels(80);
    }
    return targetCache["전체"];
  }

  function loadLogoTargets(name) {
    const src = LOGO_FILES[name];
    if (!src || loadingState[name]) return;
    loadingState[name] = true;
    const img = new Image();
    img.onload = function () {
      offCtx.clearRect(0, 0, SAMPLE_W, SAMPLE_H);
      const padX = 16;
      const padY = 16;
      const scale = Math.min(
        (SAMPLE_W - padX * 2) / Math.max(1, img.naturalWidth || SAMPLE_W),
        (SAMPLE_H - padY * 2) / Math.max(1, img.naturalHeight || SAMPLE_H)
      );
      const dw = (img.naturalWidth || SAMPLE_W) * scale;
      const dh = (img.naturalHeight || SAMPLE_H) * scale;
      offCtx.drawImage(img, (SAMPLE_W - dw) * 0.5, (SAMPLE_H - dh) * 0.5, dw, dh);
      const pts = sampleOffscreenPixels(80);
      if (pts.length > 50) {
        targetCache[name] = pts;
        if (currentLab === name) {
          applyTargets(name, reducedMotion);
          drawFrame();
        }
      }
    };
    img.src = src;
  }

  function getTargets(name) {
    if (name === "전체") return getDefaultTargets();
    if (targetCache[name]) return targetCache[name];
    if (LOGO_FILES[name]) {
      loadLogoTargets(name);
    }
    return null;
  }

  const particles = [];
  for (let i = 0; i < POOL_SIZE; i++) {
    particles.push({
      nx: (Math.random() - 0.5) * 1.4,
      ny: (Math.random() - 0.5) * 1.2,
      tnx: 0,
      tny: 0,
      r: 96,
      g: 165,
      b: 250,
      tr: 96,
      tg: 165,
      tb: 250,
      seed: i * 0.31,
      size: 1.35 + (i % 3) * 0.16
    });
  }

  function applyTargets(labName, instant) {
    currentLab = PALETTES[labName] ? labName : "전체";
    const targets = getTargets(currentLab);
    if (!targets) return;
    const isDark = document.documentElement.getAttribute("data-theme") === "dark";
    const pair = PALETTES[currentLab][isDark ? "dark" : "light"];
    const c1 = pair[0];
    const c2 = pair[1];

    for (let i = 0; i < POOL_SIZE; i++) {
      const p = particles[i];
      const tgt = targets[i % targets.length];
      p.tnx = tgt.nx;
      p.tny = tgt.ny;
      const mix = Math.min(1, Math.max(0, (tgt.nx + 1) * 0.5));
      p.tr = lerp(c1[0], c2[0], mix);
      p.tg = lerp(c1[1], c2[1], mix);
      p.tb = lerp(c1[2], c2[2], mix);
      if (instant) {
        p.nx = p.tnx;
        p.ny = p.tny;
        p.r = p.tr;
        p.g = p.tg;
        p.b = p.tb;
      }
    }
  }

  let width = 0;
  let height = 0;
  let dpr = 1;
  let phase = 0;
  const reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  function resize() {
    const rect = canvas.getBoundingClientRect();
    width = Math.max(1, rect.width);
    height = Math.max(1, rect.height);
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function drawFrame() {
    ctx.clearRect(0, 0, width, height);
    const isDark = document.documentElement.getAttribute("data-theme") === "dark";

    const stageRect = canvas.getBoundingClientRect();
    const textEl = document.querySelector(".hero-text-col--briefing");
    const textRect = textEl ? textEl.getBoundingClientRect() : null;
    const isStacked = width < 960;
    let spanX, spanY, cx, cy;
    if (isStacked) {
      const gap = 18;
      const textBottom = textRect ? (textRect.bottom - stageRect.top) + gap : height * 0.42;
      const availH = Math.max(140, height - textBottom - gap);
      spanX = Math.min(width * 0.36, availH * 0.66, 134);
      spanY = spanX * (SAMPLE_H / SAMPLE_W);
      cx = width * 0.50;
      cy = textBottom + availH * 0.50;
    } else {
      const textRight = textRect ? (textRect.right - stageRect.left) + 28 : width * 0.58;
      const availW = Math.max(220, width - textRight - 16);
      spanX = Math.min(availW * 0.46, height * 0.62, 178);
      spanY = spanX * (SAMPLE_H / SAMPLE_W);
      cx = Math.max(textRight + spanX, width * 0.76);
      cy = Math.max(spanY + 20, height * 0.53);
    }

    const pair = PALETTES[currentLab][isDark ? "dark" : "light"];
    const c1 = pair[0];
    const maxSafeGlow = Math.max(24, Math.min(cx, width - cx, cy, height - cy) * 0.92);
    const glowR = Math.min(spanX * 1.05, maxSafeGlow);
    const glow = ctx.createRadialGradient(cx, cy, glowR * 0.08, cx, cy, glowR);
    glow.addColorStop(0, "rgba(" + c1[0] + "," + c1[1] + "," + c1[2] + "," + (isDark ? "0.14" : "0.15") + ")");
    glow.addColorStop(0.55, "rgba(" + c1[0] + "," + c1[1] + "," + c1[2] + "," + (isDark ? "0.045" : "0.05") + ")");
    glow.addColorStop(1, "rgba(" + c1[0] + "," + c1[1] + "," + c1[2] + ",0)");
    ctx.fillStyle = glow;
    ctx.beginPath();
    ctx.arc(cx, cy, glowR, 0, Math.PI * 2);
    ctx.fill();

    const baseAlpha = isDark ? 0.88 : 0.93;

    for (let i = 0; i < POOL_SIZE; i++) {
      const p = particles[i];
      const wobbleX = reducedMotion ? 0 : Math.sin(phase * 1.4 + p.seed) * 0.38;
      const wobbleY = reducedMotion ? 0 : Math.cos(phase * 1.2 + p.seed * 1.3) * 0.38;
      const sx = cx + p.nx * spanX + wobbleX;
      const sy = cy + p.ny * spanY + wobbleY;

      const shimmer = 0.88 + 0.12 * Math.sin(phase * 2 + p.seed);
      ctx.fillStyle =
        "rgba(" +
        Math.round(p.r) + "," +
        Math.round(p.g) + "," +
        Math.round(p.b) + "," +
        (baseAlpha * shimmer).toFixed(3) +
        ")";
      ctx.beginPath();
      ctx.arc(sx, sy, p.size, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  function tick() {
    phase += 0.03;
    for (let i = 0; i < POOL_SIZE; i++) {
      const p = particles[i];
      p.nx += (p.tnx - p.nx) * 0.13;
      p.ny += (p.tny - p.ny) * 0.13;
      p.r += (p.tr - p.r) * 0.09;
      p.g += (p.tg - p.g) * 0.09;
      p.b += (p.tb - p.b) * 0.09;
    }
    drawFrame();
    window.requestAnimationFrame(tick);
  }

  window.SentryRadarAiDots = {
    focusLab: function (labName) {
      applyTargets(labName || "전체", reducedMotion);
      drawFrame();
    }
  };

  resize();
  applyTargets("전체", true);
  drawFrame();
  Object.keys(LOGO_FILES).forEach(loadLogoTargets);

  if (!reducedMotion) {
    window.requestAnimationFrame(tick);
  }

  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(function () {
      resize();
      drawFrame();
    });
    ro.observe(canvas);
  } else {
    window.addEventListener("resize", function () {
      resize();
      drawFrame();
    });
  }

  if (typeof MutationObserver !== "undefined") {
    const mo = new MutationObserver(function () {
      applyTargets(currentLab, true);
      drawFrame();
    });
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  }
})();
