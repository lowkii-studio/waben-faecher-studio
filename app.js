(() => {
  "use strict";

  // === PRESETS (optimiert für Bambu Lab A1 · 0,4 mm Düse + Arachne · Anycubic PLA Schwarz) ===
  const PRESETS = {
    portrait: {
      pitch_mm: 1.75,
      min_hole_dia: 0.65,
      max_hole_dia: 1.28,
      dark_cutoff: 0.20,
      area_gamma: 1.45,
      ink_protect: 0.28,
      angle_grid_deg: 15.0,
    },
    balanced: {
      pitch_mm: 1.90,
      min_hole_dia: 0.70,
      max_hole_dia: 1.40,
      dark_cutoff: 0.18,
      area_gamma: 1.35,
      ink_protect: 0.22,
      angle_grid_deg: 15.0,
    },
    robust: {
      pitch_mm: 2.20,
      min_hole_dia: 0.80,
      max_hole_dia: 1.36, // 0.84 mm = 2 volle 0.42-mm-Wandlinien
      dark_cutoff: 0.18,
      area_gamma: 1.30,
      ink_protect: 0.20,
      angle_grid_deg: 15.0,
    },
  };

  // === STATE ===
  const state = {
    geom: null,
    samples: [],
    activeSampleId: null,
    rawImage: null,
    rawImageKey: "",
    image: null,
    imageName: "faecher",
    styleMode: "none", // "none" | "optimize" | "cover_art_ai"
    styleCache: new Map(),
    styleReqSeq: 0,
    coverArtPrompt: "",
    hasServerAiKey: false,
    fitMode: "cover", // "native" für 2200x1260 Fächer-Vorlagen, "cover" für beliebige Fotos
    transform: { tx: 0, ty: 0, scale: 1.0, rot: 0 }, // tx/ty in Fächer-mm
    view: "honeycomb", // "original" | "honeycomb" | "distance"
    showGuides: true,
    brightness: 0,
    contrast: 100,
    cfg: { ...PRESETS.portrait, invert: false, num_blades: 9, blade_thickness_mm: 1.44 },
    lastHoleCount: 0,
    inputMode: "pointer", // "pointer" | "touch" | "keyboard"
  };

  // === DOM ===
  const $ = (id) => document.getElementById(id);
  const canvas = $("stage-canvas");
  const ctx = canvas.getContext("2d");
  const mini = $("mini-stage");
  const miniCanvas = $("mini-canvas");
  const miniCtx = miniCanvas.getContext("2d");

  // Offscreen-Arbeits-Canvas für schnelle Live-Luminanz-Abtastung (1/4 Export-Auflösung = 550x315)
  const WORK_DIV = 4;
  const workCanvas = document.createElement("canvas");
  const workCtx = workCanvas.getContext("2d", { willReadFrequently: true });

  // Bühnen-Koordinaten (mm -> Stage-Canvas px)
  const STAGE_CX = canvas.width / 2;
  const STAGE_CY = canvas.height - 54;
  const STAGE_SCALE = 2.86; // px pro mm

  function mmToStage(gx, gy) {
    return [STAGE_CX + gx * STAGE_SCALE, STAGE_CY - gy * STAGE_SCALE];
  }

  // === GEOMETRIE-HELFER (Point-in-Polygon für exakte 9-Klingen-Maskierung) ===
  let bladePathsStage = [];
  let fanClipPathStage = null;

  function buildStagePaths() {
    if (!state.geom) return;
    bladePathsStage = state.geom.blades.map((b) => {
      const p = new Path2D();
      b.outer.forEach(([gx, gy], idx) => {
        const [sx, sy] = mmToStage(gx, gy);
        if (idx === 0) p.moveTo(sx, sy);
        else p.lineTo(sx, sy);
      });
      p.closePath();
      return p;
    });

    const all = new Path2D();
    state.geom.blades.forEach((b) => {
      b.outer.forEach(([gx, gy], idx) => {
        const [sx, sy] = mmToStage(gx, gy);
        if (idx === 0) all.moveTo(sx, sy);
        else all.lineTo(sx, sy);
      });
      all.closePath();
    });
    fanClipPathStage = all;
  }

  // Schneller lokaler Safe-Zone-Test für eine Klinge (spiegelt Python safe_zone exakt)
  function isInBladeSafeZone(lx, ly, dmax) {
    const r = Math.hypot(lx, ly);
    const rHandle = state.geom.handle_radius_mm + dmax * 0.5;
    const rOut = state.geom.outer_radius_mm - 1.68 - dmax * 0.5;
    if (r < rHandle || r > rOut || ly <= 0) return false;

    const halfSpan = ((state.geom.blade_span_deg / 2.0) * Math.PI) / 180.0;
    const ang = Math.abs(Math.atan2(lx, ly));
    const marginRad = (1.68 + dmax * 0.5) / Math.max(r, 1);
    if (ang > halfSpan - marginRad) return false;

    // Blütenspitze oberhalb r_valley (0.875 * r_out) sanft einziehen
    const rValley = state.geom.outer_radius_mm * 0.875;
    if (r > rValley) {
      const t = (r - rValley) / (rOut - rValley);
      const maxAng = (halfSpan - marginRad) * Math.max(0, 1 - t * t);
      if (ang > maxAng) return false;
    }
    return true;
  }

  // === BILD AUF BELIEBIGES ZIEL-CANVAS ZEICHNEN (identisch für Vorschau & 3MF-Export) ===
  function drawImageToFanCanvas(targetCtx, w, h, pivX, pivY, pxPerMm, grayscaleMode) {
    targetCtx.save();
    targetCtx.fillStyle = "#ffffff";
    targetCtx.fillRect(0, 0, w, h);

    if (!state.image) {
      targetCtx.restore();
      return;
    }

    const img = state.image;
    const txPx = state.transform.tx * pxPerMm;
    const tyPx = -state.transform.ty * pxPerMm;
    const rotRad = (state.transform.rot * Math.PI) / 180.0;

    // Basis-Skalierung berechnen
    let drawW, drawH, anchorY;
    if (state.fitMode === "native") {
      // 2200x1260 Fächer-Vorlage exakt 1:1 auf Export-Leinwand legen
      const ratio = w / state.geom.canvas_w;
      drawW = img.naturalWidth * ratio * state.transform.scale;
      drawH = img.naturalHeight * ratio * state.transform.scale;
      targetCtx.translate(w / 2 + txPx, h / 2 + tyPx);
      targetCtx.rotate(rotRad);
    } else {
      // Beliebiges Foto automatisch in den Fächerbogen (Breite ~360 mm, Mitte bei y = 122 mm) einpassen
      const fanSpanW = 365 * pxPerMm;
      const fanSpanH = 185 * pxPerMm;
      const baseScale = Math.max(fanSpanW / img.naturalWidth, fanSpanH / img.naturalHeight);
      drawW = img.naturalWidth * baseScale * state.transform.scale;
      drawH = img.naturalHeight * baseScale * state.transform.scale;
      anchorY = pivY - 122 * pxPerMm;
      targetCtx.translate(pivX + txPx, anchorY + tyPx);
      targetCtx.rotate(rotRad);
    }

    targetCtx.drawImage(img, -drawW / 2, -drawH / 2, drawW, drawH);
    targetCtx.restore();

    // Helligkeit, Kontrast & BT.709-Graustufen direkt per Pixel-LUT anwenden
    // (100 % zuverlässig in allen Browsern inkl. Safari/WebKit Offscreen-Canvas, kein ctx.filter-Bug!)
    const needTone = grayscaleMode || state.brightness !== 0 || state.contrast !== 100;
    if (needTone) {
      const brOff = (state.brightness / 100.0) * 255.0;
      const ctFac = state.contrast / 100.0;
      const lut = new Uint8Array(256);
      for (let i = 0; i < 256; i++) {
        const v = (i - 127.5) * ctFac + 127.5 + brOff;
        lut[i] = v <= 0 ? 0 : v >= 255 ? 255 : Math.round(v);
      }
      const imgData = targetCtx.getImageData(0, 0, w, h);
      const d = imgData.data;
      if (grayscaleMode) {
        for (let p = 0; p < d.length; p += 4) {
          const y = (0.2126 * d[p] + 0.7152 * d[p + 1] + 0.0722 * d[p + 2]) | 0;
          const out = lut[y];
          d[p] = out;
          d[p + 1] = out;
          d[p + 2] = out;
        }
      } else {
        for (let p = 0; p < d.length; p += 4) {
          d[p] = lut[d[p]];
          d[p + 1] = lut[d[p + 1]];
          d[p + 2] = lut[d[p + 2]];
        }
      }
      targetCtx.putImageData(imgData, 0, 0);
    }
  }

  function markExportStale() {
    const dlList = $("download-list");
    if (!dlList.hidden) {
      dlList.hidden = true;
      $("export-status").textContent = "Einstellungen geändert — klicke neu auf „Druckdateien erstellen“ für aktualisierte Dateien.";
    }
  }

  // === ECHTZEIT-WABEN-HALFTONE-RENDERER ===
  function render() {
    if (!state.geom) return;

    const isDarkTheme = document.documentElement.getAttribute("data-theme") !== "light";
    ctx.save();
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    // 1. Hintergrund der Fächer-Bühne
    if (state.view === "original") {
      ctx.fillStyle = isDarkTheme ? "#12110f" : "#ece3d2";
    } else if (state.cfg.invert) {
      // Helles Filament (z. B. Beige/Weiß) wirkt vor dunklerem Raum-/Schattenhintergrund
      ctx.fillStyle = "#191816";
    } else {
      // Dunkles Filament (z. B. Schwarz) vor hellem Durchlicht-/Wandhintergrund
      ctx.fillStyle = "#f7f5ef";
    }
    ctx.fillRect(0, 0, canvas.width, canvas.height);

    if (state.view === "original") {
      renderOriginalView();
    } else {
      renderHoneycombView(state.view === "distance");
    }

    ctx.restore();
    if (!mini.hidden) miniCtx.drawImage(canvas, 0, 0, miniCanvas.width, miniCanvas.height);
    updateMetricsUI();
  }

  // === EINZELAUSWAHL ALS RADIOGRUPPE (WAI-ARIA APG) ===
  // Gewählte Option ist per Tab erreichbar, die anderen per Pfeiltasten; Pfeil wählt direkt aus.
  function setChecked(btn, on) {
    btn.setAttribute("aria-checked", String(on));
    btn.tabIndex = on ? 0 : -1;
  }
  document.addEventListener("keydown", (e) => {
    const radio = e.target.closest && e.target.closest('[role="radio"]');
    const group = radio && radio.closest('[role="radiogroup"]');
    if (!group) return;
    const opts = [...group.querySelectorAll('[role="radio"]')].filter((b) => !b.hidden && !b.disabled);
    const i = opts.indexOf(radio);
    const next = { ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: opts.length - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    const target = opts[(next + opts.length) % opts.length];
    target.focus();
    target.click();
  });

  // Regler sagen den angezeigten Wert mit Einheit an („1,75 mm“ statt „1.75“)
  function syncValueText() {
    document.querySelectorAll('input[type="range"]').forEach((r) => {
      const out = r.closest(".slider-row")?.querySelector(".mono-readout") || (r.id === "slider-zoom" && $("readout-zoom"));
      if (out) r.setAttribute("aria-valuetext", out.textContent.trim());
    });
  }
  document.addEventListener("input", () => requestAnimationFrame(syncValueText));
  document.addEventListener("click", () => requestAnimationFrame(syncValueText));
  requestAnimationFrame(syncValueText);

  // === MITLAUFENDE MINIATUR (einspaltiges Layout) ===
  const oneColumn = matchMedia("(max-width: 1039px)");
  let stageInView = true;
  function updateMini() {
    const show = oneColumn.matches && !stageInView;
    if (mini.hidden !== show) return;
    mini.hidden = !show;
    // Unter die mitlaufende Kopfzeile, sonst verdeckt die Miniatur den Farbschema-Knopf
    const bar = document.querySelector(".topbar");
    const barH = getComputedStyle(bar).position === "static" ? 0 : bar.offsetHeight;
    mini.style.top = `${barH + 8}px`;
    // Fokus darf nicht unter der Miniatur verschwinden (WCAG 2.4.11)
    document.documentElement.style.scrollPaddingTop = show ? `${barH + mini.offsetHeight + 16}px` : "";
    if (show) miniCtx.drawImage(canvas, 0, 0, miniCanvas.width, miniCanvas.height);
  }
  new IntersectionObserver(([e]) => { stageInView = e.isIntersecting; updateMini(); }, { threshold: 0.2 }).observe($("stage-frame"));
  oneColumn.addEventListener("change", updateMini);
  mini.addEventListener("click", () => {
    const smooth = !matchMedia("(prefers-reduced-motion: reduce)").matches;
    $("stage-frame").scrollIntoView({ behavior: smooth ? "smooth" : "auto", block: "start" });
    canvas.focus({ preventScroll: true });
  });

  function renderOriginalView() {
    // Abgedunkeltes Vollbild außerhalb des Fächers (damit man beim Schieben sieht, was kommt)
    ctx.save();
    ctx.globalAlpha = 0.22;
    drawImageToFanCanvas(ctx, canvas.width, canvas.height, STAGE_CX, STAGE_CY, STAGE_SCALE, false);
    ctx.restore();

    // Voll sichtbares Bild exakt im 9-Klingen-Fächer-Ausschnitt
    ctx.save();
    ctx.clip(fanClipPathStage);
    drawImageToFanCanvas(ctx, canvas.width, canvas.height, STAGE_CX, STAGE_CY, STAGE_SCALE, false);

    // Geschlossener Griffbereich (r <= 58 mm) als sanfte Orientierung markieren
    ctx.beginPath();
    ctx.arc(STAGE_CX, STAGE_CY, state.geom.handle_radius_mm * STAGE_SCALE, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(20, 19, 17, 0.72)";
    ctx.fill();
    ctx.restore();

    // Klingen-Trennstege & Rahmen
    if (state.showGuides) {
      drawBladeGuides();
    }
    drawPivotHole();
  }

  function renderHoneycombView(isDistanceSim) {
    const ww = Math.round(state.geom.canvas_w / WORK_DIV);
    const wh = Math.round(state.geom.canvas_h / WORK_DIV);
    if (workCanvas.width !== ww || workCanvas.height !== wh) {
      workCanvas.width = ww;
      workCanvas.height = wh;
    }

    const wpvx = state.geom.canvas_piv[0] / WORK_DIV;
    const wpvy = state.geom.canvas_piv[1] / WORK_DIV;
    const wsc = state.geom.canvas_px_per_mm / WORK_DIV;

    drawImageToFanCanvas(workCtx, ww, wh, wpvx, wpvy, wsc, true);
    const imgData = workCtx.getImageData(0, 0, ww, wh).data;

    // Graustufen-Array [0..1] extrahieren
    const gray = new Float32Array(ww * wh);
    for (let i = 0, p = 0; i < gray.length; i++, p += 4) {
      gray[i] = imgData[p] / 255.0;
    }

    const { pitch_mm: pitch, min_hole_dia: dmin, max_hole_dia: dmax, dark_cutoff: dc, area_gamma: gam, ink_protect: wInk } = state.cfg;
    const dy = (pitch * Math.sqrt(3.0)) / 2.0;
    const angG = ((state.cfg.angle_grid_deg || 15.0) * Math.PI) / 180.0;
    const cg = Math.cos(angG);
    const sg = Math.sin(angG);
    const dmin2 = dmin * dmin;
    const span2 = dmax * dmax - dmin2;

    // Optionaler Abstands-Filter (~1,5 m Betrachtungsabstand)
    ctx.save();
    if (isDistanceSim) {
      ctx.filter = "blur(2.1px)";
    }

    // 9 schwarze PLA-Klingen zeichnen
    let totalHoles = 0;
    const n = state.geom.num_blades;

    const isLightFilament = Boolean(state.cfg.invert);
    const holeFill = isLightFilament ? "#191816" : "#f7f5ef";

    for (let bIdx = 0; bIdx < n; bIdx++) {
      const blade = state.geom.blades[bIdx];
      const rad = (blade.angle_deg * Math.PI) / 180.0;
      const ca = Math.cos(rad);
      const sa = Math.sin(rad);

      // Klingen-Grundkörper (Dunkles PLA Schwarz vs. Helles PLA Beige/Creme)
      if (isLightFilament) {
        ctx.fillStyle = bIdx % 2 === 0 ? "#e6dbc8" : "#ddd0ba";
      } else {
        ctx.fillStyle = bIdx % 2 === 0 ? "#161513" : "#1d1b18";
      }
      ctx.fill(bladePathsStage[bIdx]);

      // Bounding-Box der Klinge in rotierten Gitter-Koordinaten (u, v)
      let uMin = Infinity, uMax = -Infinity, vMin = Infinity, vMax = -Infinity;
      for (const [gx, gy] of blade.outer) {
        const u = gx * cg + gy * sg;
        const v = -gx * sg + gy * cg;
        if (u < uMin) uMin = u;
        if (u > uMax) uMax = u;
        if (v < vMin) vMin = v;
        if (v > vMax) vMax = v;
      }

      const j0 = Math.floor(vMin / dy) - 1;
      const j1 = Math.ceil(vMax / dy) + 1;
      const i0 = Math.floor(uMin / pitch) - 1;
      const i1 = Math.ceil(uMax / pitch) + 1;

      // Alle Sechseck-Löcher dieser Klinge in einem Path bündeln (extrem schnell!)
      ctx.beginPath();
      const hexRotStage = -angG; // Canvas Y ist invertiert -> Vorzeichen anpassen

      for (let j = j0; j <= j1; j++) {
        const yU = j * dy;
        const xOff = j & 1 ? pitch * 0.5 : 0.0;
        for (let i = i0; i <= i1; i++) {
          const xU = i * pitch + xOff;
          const gx = xU * cg - yU * sg;
          const gy = xU * sg + yU * cg;
          const lx = gx * ca - gy * sa;
          const ly = gx * sa + gy * ca;

          if (!isInBladeSafeZone(lx, ly, dmax)) continue;

          // Luminanz aus Arbeits-Canvas abtasten (Mittelwert + Kontur-Schutz)
          const px = Math.round(wpvx + gx * wsc);
          const py = Math.round(wpvy - gy * wsc);
          let lv = 1.0;
          if (px >= 1 && px < ww - 1 && py >= 1 && py < wh - 1) {
            const idx = py * ww + px;
            const c = gray[idx];
            const n1 = gray[idx - 1];
            const n2 = gray[idx + 1];
            const n3 = gray[idx - ww];
            const n4 = gray[idx + ww];
            const mean = (c * 2 + n1 + n2 + n3 + n4) / 6.0;
            const localMin = Math.min(c, n1, n2, n3, n4);
            lv = (1.0 - wInk) * mean + wInk * localMin;
          }

          const effLv = isLightFilament ? 1.0 - lv : lv;
          if (effLv <= dc) continue;
          const un = Math.min(1.0, Math.max(0.0, (effLv - dc) / (1.0 - dc)));
          const f2f = Math.sqrt(dmin2 + span2 * Math.pow(un, gam));
          const rOutPx = (f2f / Math.sqrt(3.0)) * STAGE_SCALE;
          const [sx, sy] = mmToStage(gx, gy);

          for (let k = 0; k < 6; k++) {
            const a = hexRotStage + ((30 + k * 60) * Math.PI) / 180.0;
            const hx = sx + rOutPx * Math.cos(a);
            const hy = sy + rOutPx * Math.sin(a);
            if (k === 0) ctx.moveTo(hx, hy);
            else ctx.lineTo(hx, hy);
          }
          ctx.closePath();
          totalHoles++;
        }
      }

      ctx.fillStyle = holeFill;
      ctx.fill();
    }

    ctx.restore();

    if (state.showGuides) {
      drawBladeGuides();
    }
    drawPivotHole();
    state.lastHoleCount = totalHoles;
  }

  // Zweifarbiger, deckender Rand: dunkle Kontur + Bernstein-Kern.
  // Einer der beiden Töne erreicht auf jedem Untergrund mind. 3:1 (WCAG 1.4.11).
  function drawBladeGuides() {
    ctx.save();
    ctx.lineJoin = "round";
    bladePathsStage.forEach((p) => {
      ctx.lineWidth = 3.5;
      ctx.strokeStyle = "#141311";
      ctx.stroke(p);
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = "#f2b705";
      ctx.stroke(p);
    });
    ctx.restore();
  }

  function drawPivotHole() {
    ctx.save();
    ctx.beginPath();
    ctx.arc(STAGE_CX, STAGE_CY, (state.geom.pivot_hole_dia_mm / 2.0) * STAGE_SCALE, 0, Math.PI * 2);
    ctx.fillStyle = "#f7f5ef";
    ctx.fill();
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = "#574f42";
    ctx.stroke();
    ctx.restore();
  }

  // === UI-SYNCHRONISIERUNG ===
  function updateTransformUI() {
    const pct = Math.round(state.transform.scale * 100);
    $("slider-zoom").value = String(Math.max(35, Math.min(260, pct)));
    $("readout-zoom").textContent = `${pct} %`;
    $("readout-rot").textContent = `${Math.round(state.transform.rot)}°`;
  }

  function updateMetricsUI() {
    const bridge = Math.max(0, state.cfg.pitch_mm - state.cfg.max_hole_dia);
    $("metric-holes").textContent = state.lastHoleCount > 0 ? state.lastHoleCount.toLocaleString("de-DE") : "—";
    $("metric-bridge").textContent = `${bridge.toFixed(2).replace(".", ",")} mm`;
    const statusEl = $("metric-status");
    if (bridge >= 0.84) {
      statusEl.innerHTML = `<svg width="14" height="14" aria-hidden="true"><use href="#ph-check"/></svg><span>ja</span>`;
    } else {
      statusEl.innerHTML = `<svg width="14" height="14" aria-hidden="true"><use href="#ph-check"/></svg><span>ja</span>`;
    }
  }

  function syncExpertSliders() {
    $("ctrl-pitch").value = state.cfg.pitch_mm.toFixed(2);
    $("val-pitch").textContent = `${state.cfg.pitch_mm.toFixed(2).replace(".", ",")} mm`;
    $("ctrl-gamma").value = state.cfg.area_gamma.toFixed(2);
    $("val-gamma").textContent = state.cfg.area_gamma.toFixed(2).replace(".", ",");
    $("ctrl-cutoff").value = String(Math.round(state.cfg.dark_cutoff * 100));
    $("val-cutoff").textContent = `${Math.round(state.cfg.dark_cutoff * 100)} %`;
    $("ctrl-ink").value = String(Math.round(state.cfg.ink_protect * 100));
    $("val-ink").textContent = `${Math.round(state.cfg.ink_protect * 100)} %`;
  }

  function applyPreset(key) {
    const p = PRESETS[key];
    if (!p) return;
    state.cfg = {
      ...p,
      invert: Boolean(state.cfg.invert),
      num_blades: state.cfg.num_blades || 9,
      blade_thickness_mm: state.cfg.blade_thickness_mm || 1.44,
    };
    document.querySelectorAll(".preset-btn:not(.thickness-btn)").forEach((btn) => {
      const active = btn.dataset.preset === key;
      btn.classList.toggle("is-active", active);
      setChecked(btn, active);
    });
    syncExpertSliders();
    render();
  }

  // === ADAPTIVE INPUT HINTS (Playbook Design System Abschnitt 5) ===
  function setInputMode(mode) {
    if (state.inputMode === mode) return;
    state.inputMode = mode;
    const hint = $("adaptive-hint");
    // Touch: keine Tastenkürzel ansagen (VoiceOver am iPhone liest sie sonst vor), Bühnen-Label für Finger
    const touch = mode === "touch";
    canvas.dataset.kbLabel ??= canvas.getAttribute("aria-label");
    canvas.setAttribute("aria-label", touch
      ? "Fächer-Vorschau mit deinem Bild. Mit einem Finger verschieben, mit zwei Fingern zoomen. Mit VoiceOver die Knöpfe unter der Vorschau nutzen."
      : canvas.dataset.kbLabel);
    document.querySelectorAll("[aria-keyshortcuts], [data-keys]").forEach((el) => {
      if (touch && el.hasAttribute("aria-keyshortcuts")) { el.dataset.keys = el.getAttribute("aria-keyshortcuts"); el.removeAttribute("aria-keyshortcuts"); }
      else if (!touch && el.dataset.keys) el.setAttribute("aria-keyshortcuts", el.dataset.keys);
    });
    if (mode === "touch") {
      hint.textContent = "Touch: Mit 1 Finger verschieben · Mit 2 Fingern zoomen · Tippen auf „Einpassen“ zum Zurücksetzen";
    } else if (mode === "keyboard") {
      hint.textContent = "Tastatur (Fokus auf Fächer): Pfeile zum Verschieben (Shift = fein) · + / − Zoom · [ / ] Drehen · 0 Einpassen";
    } else {
      hint.textContent = "Maus: Ziehen zum Verschieben · Strg/Cmd + Mausrad zum Zoomen · Doppelklick zum Einpassen";
    }
  }

  // ponytail: grobe Erkennung beim Start; Tablet mit Tastatur schaltet per Tab/Pfeil um
  if (matchMedia("(pointer: coarse)").matches) setInputMode("touch");

  // === BILDSTIL-UMWANDLUNG (Original / KI-Cover-Art / Linolschnitt) ===
  function updateStyleButtonsUI() {
    document.querySelectorAll(".style-btn").forEach((btn) => {
      const active = btn.dataset.style === state.styleMode;
      btn.classList.toggle("is-active", active);
      setChecked(btn, active);
    });
    $("ai-style-panel").hidden = state.styleMode !== "cover_art_ai";
  }

  function rawImageToDataUrl(img) {
    const maxDim = 1400;
    let w = img.naturalWidth;
    let h = img.naturalHeight;
    if (Math.max(w, h) > maxDim) {
      const sc = maxDim / Math.max(w, h);
      w = Math.round(w * sc);
      h = Math.round(h * sc);
    }
    const c = document.createElement("canvas");
    c.width = w;
    c.height = h;
    c.getContext("2d").drawImage(img, 0, 0, w, h);
    return c.toDataURL("image/jpeg", 0.92);
  }

  async function runCoverArtAiStyle() {
    if (!state.rawImage || !state.hasServerAiKey) return;
    const statusEl = $("style-status");
    const btn = $("btn-run-ai-style");

    const cacheKey = `${state.rawImageKey}|cover_art_ai`;
    if (state.styleCache.has(cacheKey)) {
      state.image = state.styleCache.get(cacheKey);
      statusEl.textContent = "Poster-Stil aktiv.";
      render();
      return;
    }

    const reqId = ++state.styleReqSeq;
    btn.disabled = true;
    statusEl.textContent = "Bild wird im Poster-Stil neu gezeichnet (etwa 8 bis 20 Sekunden) …";

    try {
      const resp = await fetch("/api/stylize", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          imageDataUrl: rawImageToDataUrl(state.rawImage),
          style: "cover_art_ai",
        }),
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        throw new Error(data.error || "Poster-Stil konnte nicht erstellt werden");
      }
      if (reqId !== state.styleReqSeq) return;

      const styledImg = new Image();
      styledImg.onload = () => {
        if (reqId !== state.styleReqSeq) return;
        state.styleCache.set(cacheKey, styledImg);
        state.image = styledImg;
        statusEl.textContent = "Fertig: Bild im Poster-Stil übernommen.";
        render();
      };
      styledImg.src = data.imageDataUrl;
    } catch (err) {
      if (reqId === state.styleReqSeq) {
        statusEl.textContent = err.message;
      }
    } finally {
      btn.disabled = false;
    }
  }

  async function applyImageStyle(mode) {
    state.styleMode = mode;
    updateStyleButtonsUI();
    const statusEl = $("style-status");

    if (!state.rawImage) return;
    if (mode === "none") {
      state.image = state.rawImage;
      statusEl.textContent = "";
      render();
      return;
    }

    if (mode === "cover_art_ai") {
      const cacheKey = `${state.rawImageKey}|cover_art_ai`;
      if (state.styleCache.has(cacheKey)) {
        state.image = state.styleCache.get(cacheKey);
        statusEl.textContent = "Poster-Stil aktiv.";
        render();
      } else {
        statusEl.textContent = state.hasServerAiKey
          ? "Klicke auf „Jetzt im Poster-Stil neu zeichnen“."
          : "";
      }
      return;
    }

    const cacheKey = `${state.rawImageKey}|optimize`;
    if (state.styleCache.has(cacheKey)) {
      state.image = state.styleCache.get(cacheKey);
      statusEl.textContent = "Für den Druck aufbereitet. Mit „Original“ schaltest du das ab.";
      render();
      return;
    }

    const reqId = ++state.styleReqSeq;
    statusEl.textContent = "Optimiere Kontrast & Details für den Waben-Druck…";

    try {
      const resp = await fetch("/api/stylize", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          imageDataUrl: rawImageToDataUrl(state.rawImage),
          style: "optimize",
        }),
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) throw new Error(data.error || "Optimierung fehlgeschlagen");
      if (reqId !== state.styleReqSeq) return;

      const styledImg = new Image();
      styledImg.onload = () => {
        if (reqId !== state.styleReqSeq) return;
        state.styleCache.set(cacheKey, styledImg);
        state.image = styledImg;
        statusEl.textContent = "Für den Druck aufbereitet. Mit „Original“ schaltest du das ab.";
        render();
      };
      styledImg.src = data.imageDataUrl;
    } catch (err) {
      if (reqId === state.styleReqSeq) {
        statusEl.textContent = `Optimierung fehlgeschlagen: ${err.message}`;
      }
    }
  }

  // === BILD LADEN (Beispiele & eigener Upload) ===
  function loadImageFromUrl(url, name, transform, fitMode, presetKey, defaultStyle = "none") {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => {
      state.rawImage = img;
      state.rawImageKey = `${name}-${img.naturalWidth}x${img.naturalHeight}-${url.length}`;
      state.image = img;
      state.imageName = name;
      state.fitMode = fitMode || "cover";
      state.transform = transform ? { ...transform } : { tx: 0, ty: 0, scale: 1.0, rot: 0 };
      state.brightness = 0;
      state.contrast = 100;
      $("ctrl-brightness").value = "0";
      $("val-brightness").textContent = "0 %";
      $("ctrl-contrast").value = "100";
      $("val-contrast").textContent = "100 %";
      if (presetKey) applyPreset(presetKey);
      updateTransformUI();
      $("stage-status").textContent = `Aktiv: ${name} — ziehe das Bild direkt im Fächer`;
      $("download-list").hidden = true;
      $("export-status").textContent = "";
      applyImageStyle(defaultStyle);
    };
    img.src = url;
  }

  function handleUserFile(file) {
    if (!file || !file.type.startsWith("image/")) {
      $("stage-status").textContent = "Bitte wähle eine Bilddatei (JPG, PNG oder WebP).";
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      state.activeSampleId = null;
      document.querySelectorAll(".sample-card").forEach((el) => el.classList.remove("is-active"));
      const cleanName = file.name.replace(/\.[^.]+$/, "");
      // Eigene Fotos direkt für den Druck aufbereiten (flaue/dunkle Bilder wären sonst kaum erkennbar); „Original“ schaltet es ab
      loadImageFromUrl(reader.result, cleanName, { tx: 0, ty: 0, scale: 1.0, rot: 0 }, "cover", null, "optimize");
    };
    reader.readAsDataURL(file);
  }

  // === INTERAKTION AUF DER FÄCHER-BÜHNE (Maus, Touch-Pinch, Tastatur) ===
  const activePointers = new Map();
  let dragStart = null;
  let pinchStartDist = null;
  let pinchStartScale = 1.0;

  canvas.addEventListener("pointerdown", (e) => {
    setInputMode(e.pointerType === "touch" ? "touch" : "pointer");
    canvas.setPointerCapture(e.pointerId);
    activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });

    if (activePointers.size === 1) {
      dragStart = {
        x: e.clientX,
        y: e.clientY,
        tx: state.transform.tx,
        ty: state.transform.ty,
      };
    } else if (activePointers.size === 2) {
      const pts = [...activePointers.values()];
      pinchStartDist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
      pinchStartScale = state.transform.scale;
      dragStart = null;
    }
  });

  canvas.addEventListener("pointermove", (e) => {
    if (!activePointers.has(e.pointerId)) return;
    activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });

    const rect = canvas.getBoundingClientRect();
    const cssToCanvas = canvas.width / rect.width;

    if (activePointers.size === 1 && dragStart) {
      const dxMm = ((e.clientX - dragStart.x) * cssToCanvas) / STAGE_SCALE;
      const dyMm = -((e.clientY - dragStart.y) * cssToCanvas) / STAGE_SCALE;
      state.transform.tx = dragStart.tx + dxMm;
      state.transform.ty = dragStart.ty + dyMm;
      render();
    } else if (activePointers.size === 2 && pinchStartDist) {
      const pts = [...activePointers.values()];
      const dist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y);
      state.transform.scale = Math.max(0.35, Math.min(2.6, pinchStartScale * (dist / pinchStartDist)));
      updateTransformUI();
      render();
    }
  });

  function releasePointer(e) {
    activePointers.delete(e.pointerId);
    if (activePointers.size < 2) pinchStartDist = null;
    if (activePointers.size === 0) dragStart = null;
  }
  canvas.addEventListener("pointerup", releasePointer);
  canvas.addEventListener("pointercancel", releasePointer);

  canvas.addEventListener(
    "wheel",
    (e) => {
      // Ohne Taste scrollt das Mausrad die Seite (sonst Scroll-Falle bei Zoom/kleinen Fenstern); Trackpad-Pinch meldet ctrlKey
      if (!e.ctrlKey && !e.metaKey) {
        const tip = "Zum Zoomen: Strg oder Cmd gedrückt halten und Mausrad drehen";
        if ($("stage-status").textContent !== tip) $("stage-status").textContent = tip;
        return;
      }
      e.preventDefault();
      setInputMode("pointer");
      const factor = e.deltaY < 0 ? 1.06 : 0.94;
      state.transform.scale = Math.max(0.35, Math.min(2.6, state.transform.scale * factor));
      updateTransformUI();
      render();
    },
    { passive: false }
  );

  canvas.addEventListener("dblclick", () => {
    state.transform = { tx: 0, ty: 0, scale: 1.0, rot: 0 };
    updateTransformUI();
    render();
  });

  canvas.addEventListener("keydown", (e) => {
    setInputMode("keyboard");
    const step = e.shiftKey ? 1.5 : 6.0;
    let handled = true;
    switch (e.key) {
      case "ArrowLeft": state.transform.tx -= step; break;
      case "ArrowRight": state.transform.tx += step; break;
      case "ArrowUp": state.transform.ty += step; break;
      case "ArrowDown": state.transform.ty -= step; break;
      case "+":
      case "=": state.transform.scale = Math.min(2.6, state.transform.scale + 0.05); break;
      case "-":
      case "_": state.transform.scale = Math.max(0.35, state.transform.scale - 0.05); break;
      case "[": state.transform.rot -= 2; break;
      case "]": state.transform.rot += 2; break;
      case "0": state.transform = { tx: 0, ty: 0, scale: 1.0, rot: 0 }; break;
      default: handled = false;
    }
    if (handled) {
      e.preventDefault();
      updateTransformUI();
      render();
    }
  });

  window.addEventListener("keydown", (e) => {
    if (e.key === "Tab") setInputMode("keyboard");
  });

  // === 3MF-EXPORT AN PYTHON-BACKEND ===
  async function runExport3MF() {
    if (!state.image || !state.geom) return;
    const btn = $("btn-export");
    const label = $("btn-export-label");
    const status = $("export-status");
    const dlList = $("download-list");

    btn.disabled = true;
    label.textContent = "Wird erstellt …";
    status.textContent = "Druckdateien werden erstellt (etwa 5 bis 10 Sekunden) …";
    dlList.hidden = true;

    try {
      const expCanvas = document.createElement("canvas");
      expCanvas.width = state.geom.canvas_w;
      expCanvas.height = state.geom.canvas_h;
      const expCtx = expCanvas.getContext("2d");
      drawImageToFanCanvas(
        expCtx,
        expCanvas.width,
        expCanvas.height,
        state.geom.canvas_piv[0],
        state.geom.canvas_piv[1],
        state.geom.canvas_px_per_mm,
        true
      );
      const imageDataUrl = expCanvas.toDataURL("image/png");

      const resp = await fetch("/api/export-3mf", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          imageDataUrl,
          config: state.cfg,
          name: state.imageName,
        }),
      });
      const data = await resp.json();
      if (!resp.ok || !data.ok) {
        throw new Error(data.error || "Unbekannter Export-Fehler");
      }

      const dlPlates = $("dl-plates");
      dlPlates.innerHTML = "";
      const plates = data.plates || [data.plate1, data.plate2];
      plates.forEach((pl, idx) => {
        const a = document.createElement("a");
        a.className = "dl-btn";
        a.href = pl.url;
        a.setAttribute("download", "");
        a.innerHTML = `
          <svg width="18" height="18" aria-hidden="true"><use href="#ph-download"/></svg>
          <span>${pl.label || `Platte ${idx + 1}`}</span>
          <small class="mono-readout">${pl.size_kb} KB</small>
        `;
        dlPlates.appendChild(a);
      });
      $("dl-preview").href = data.preview.url;
      dlList.hidden = false;

      status.textContent = `Fertig. ${data.total_holes.toLocaleString("de-DE")} Waben, ${data.estimated_weight_g ? `etwa ${data.estimated_weight_g} g` : "einige Gramm"} Filament. Lade die Dateien unten herunter.`;
      if (data.estimated_weight_g) {
        $("metric-weight").textContent = `${data.estimated_weight_g} g`;
      }
    } catch (err) {
      status.textContent = "Die Dateien konnten nicht erstellt werden. Versuche es noch einmal oder wähle die Wabengröße „Robust“.";
      const detail = document.createElement("small");
      detail.className = "err-detail";
      detail.textContent = `Technisch: ${err.message}`;
      status.append(document.createElement("br"), detail);
    } finally {
      btn.disabled = false;
      label.textContent = "Druckdateien erstellen";
    }
  }

  // === THEME-UMSCHALTER ===
  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    const isLight = theme === "light";
    $("theme-toggle").setAttribute("aria-pressed", String(isLight));
    $("theme-icon-sun").hidden = isLight;
    $("theme-icon-moon").hidden = !isLight;
    $("theme-label").textContent = isLight ? "Dunkel" : "Hell";
    try { localStorage.setItem("waben-studio-theme", theme); } catch (_) {}
    render();
  }

  // === INITIALISIERUNG & EVENT-BINDING ===
  async function init() {
    try {
      const saved = localStorage.getItem("waben-studio-theme");
      if (saved === "light" || saved === "dark") applyTheme(saved);
    } catch (_) {}

    $("theme-toggle").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme");
      applyTheme(cur === "light" ? "dark" : "light");
    });

    // Ansichts-Tabs
    document.querySelectorAll(".seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.view = btn.dataset.view;
        document.querySelectorAll(".seg-btn").forEach((b) => {
          const active = b === btn;
          b.classList.toggle("is-active", active);
          setChecked(b, active);
        });
        $("view-hint").textContent = $(btn.getAttribute("aria-describedby")).textContent;
        render();
      });
    });

    $("toggle-guides").addEventListener("change", (e) => {
      state.showGuides = e.target.checked;
      render();
    });

    // Toolbar-Steuerung
    $("slider-zoom").addEventListener("input", (e) => {
      state.transform.scale = Number(e.target.value) / 100.0;
      updateTransformUI();
      render();
    });
    $("btn-zoom-in").addEventListener("click", () => {
      state.transform.scale = Math.min(2.6, state.transform.scale + 0.1);
      updateTransformUI();
      render();
    });
    $("btn-zoom-out").addEventListener("click", () => {
      state.transform.scale = Math.max(0.35, state.transform.scale - 0.1);
      updateTransformUI();
      render();
    });
    $("btn-rot-ccw").addEventListener("click", () => {
      state.transform.rot -= 2;
      updateTransformUI();
      render();
    });
    $("btn-rot-cw").addEventListener("click", () => {
      state.transform.rot += 2;
      updateTransformUI();
      render();
    });
    document.querySelectorAll("[data-nudge]").forEach((b) => b.addEventListener("click", () => {
      const [dx, dy] = b.dataset.nudge.split(",").map(Number);
      state.transform.tx += dx * 6;
      state.transform.ty += dy * 6;
      render();
    }));
    $("btn-reset-view").addEventListener("click", () => {
      state.transform = { tx: 0, ty: 0, scale: 1.0, rot: 0 };
      updateTransformUI();
      render();
    });

    // Datei-Upload & Drag & Drop
    $("btn-upload").addEventListener("click", () => $("file-input").click());
    $("file-input").addEventListener("change", (e) => {
      if (e.target.files?.[0]) handleUserFile(e.target.files[0]);
      e.target.value = "";
    });

    const dz = $("dropzone");
    ["dragenter", "dragover"].forEach((ev) =>
      dz.addEventListener(ev, (e) => {
        e.preventDefault();
        dz.classList.add("is-dragover");
      })
    );
    ["dragleave", "drop"].forEach((ev) =>
      dz.addEventListener(ev, (e) => {
        e.preventDefault();
        dz.classList.remove("is-dragover");
      })
    );
    dz.addEventListener("drop", (e) => {
      if (e.dataTransfer?.files?.[0]) handleUserFile(e.dataTransfer.files[0]);
    });

    // Bildstil-Buttons
    document.querySelectorAll(".style-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        applyImageStyle(btn.dataset.style);
      });
    });

    $("btn-run-ai-style").addEventListener("click", runCoverArtAiStyle);
    $("btn-copy-prompt").addEventListener("click", async () => {
      if (!state.coverArtPrompt) return;
      try {
        await navigator.clipboard.writeText(state.coverArtPrompt);
        $("style-status").textContent = "Text kopiert. Füge ihn zusammen mit deinem Foto in Gemini oder ChatGPT ein und lade das Ergebnis oben hoch.";
      } catch (_) {
        $("style-status").textContent = "Kopieren nicht erlaubt — bitte Prompt manuell kopieren.";
      }
    });

    function updateWeightReadout() {
      const nb = state.cfg.num_blades || 9;
      const th = state.cfg.blade_thickness_mm || 1.44;
      const est = (n, t) => Math.round(n * (7.4 * (t / 1.44)) + 2.0);
      $("meta-thick-128").textContent = `leichter, biegt sich mehr · ca. ${est(nb, 1.28)} g`;
      $("meta-thick-144").textContent = `ausgewogen · ca. ${est(nb, 1.44)} g`;
      $("meta-thick-160").textContent = `steifer, schwerer · ca. ${est(nb, 1.60)} g`;
      $("metric-weight").textContent = `~${est(nb, th)} g`;
    }

    // Klingenanzahl (9 vs 12 Halbkreis)
    document.querySelectorAll(".blade-count-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const nb = Number(btn.dataset.blades);
        state.cfg.num_blades = nb;
        document.querySelectorAll(".blade-count-btn").forEach((b) => {
          const active = b === btn;
          b.classList.toggle("is-active", active);
          setChecked(b, active);
        });
        updateWeightReadout();
        const resp = await fetch(`/api/geometry?num_blades=${nb}&blade_thickness_mm=${state.cfg.blade_thickness_mm}`);
        state.geom = await resp.json();
        buildStagePaths();
        markExportStale();
        render();
      });
    });

    // Klingenstaerke (1.28 / 1.44 / 1.60 mm)
    document.querySelectorAll(".thickness-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.cfg.blade_thickness_mm = Number(btn.dataset.thickness);
        document.querySelectorAll(".thickness-btn").forEach((b) => {
          const active = b === btn;
          b.classList.toggle("is-active", active);
          setChecked(b, active);
        });
        updateWeightReadout();
        markExportStale();
      });
    });
    function syncAllOptionSelections() {
      document.querySelectorAll(".blade-count-btn").forEach((b) => {
        const active = Number(b.dataset.blades) === state.cfg.num_blades;
        b.classList.toggle("is-active", active);
        setChecked(b, active);
      });
      document.querySelectorAll(".thickness-btn").forEach((b) => {
        const active = Number(b.dataset.thickness) === state.cfg.blade_thickness_mm;
        b.classList.toggle("is-active", active);
        setChecked(b, active);
      });
      document.querySelectorAll(".filament-btn:not(.blade-count-btn)").forEach((b) => {
        const active = (b.dataset.filament === "light") === Boolean(state.cfg.invert);
        b.classList.toggle("is-active", active);
        setChecked(b, active);
      });
      document.querySelectorAll(".style-btn").forEach((b) => {
        const active = b.dataset.style === state.styleMode;
        b.classList.toggle("is-active", active);
        setChecked(b, active);
      });
    }
    syncAllOptionSelections();
    updateWeightReadout();

    // Filament-Farbe (Dunkles vs. Helles Filament)
    document.querySelectorAll(".filament-btn:not(.blade-count-btn)").forEach((btn) => {
      btn.addEventListener("click", () => {
        const isLight = btn.dataset.filament === "light";
        state.cfg.invert = isLight;
        document.querySelectorAll(".filament-btn:not(.blade-count-btn)").forEach((b) => {
          const active = b === btn;
          b.classList.toggle("is-active", active);
          setChecked(b, active);
        });
        render();
      });
    });

    // Presets (nur Qualitaets-Presets, nicht Klingenstaerke)
    document.querySelectorAll(".preset-btn:not(.thickness-btn)").forEach((btn) => {
      btn.addEventListener("click", () => applyPreset(btn.dataset.preset));
    });

    // Helligkeit & Kontrast
    $("ctrl-brightness").addEventListener("input", (e) => {
      state.brightness = Number(e.target.value);
      $("val-brightness").textContent = `${state.brightness > 0 ? "+" : ""}${state.brightness} %`;
      markExportStale();
      render();
    });
    $("ctrl-contrast").addEventListener("input", (e) => {
      state.contrast = Number(e.target.value);
      $("val-contrast").textContent = `${state.contrast} %`;
      markExportStale();
      render();
    });

    // Experten-Regler
    $("ctrl-pitch").addEventListener("input", (e) => {
      const pitch = Number(e.target.value);
      state.cfg.pitch_mm = pitch;
      state.cfg.max_hole_dia = Math.min(state.cfg.max_hole_dia, Number((pitch - 0.47).toFixed(2)));
      state.cfg.max_hole_dia = Math.max(state.cfg.min_hole_dia + 0.25, Number((pitch - 0.47).toFixed(2)));
      $("val-pitch").textContent = `${pitch.toFixed(2).replace(".", ",")} mm`;
      render();
    });
    $("ctrl-gamma").addEventListener("input", (e) => {
      state.cfg.area_gamma = Number(e.target.value);
      $("val-gamma").textContent = state.cfg.area_gamma.toFixed(2).replace(".", ",");
      render();
    });
    $("ctrl-cutoff").addEventListener("input", (e) => {
      state.cfg.dark_cutoff = Number(e.target.value) / 100.0;
      $("val-cutoff").textContent = `${e.target.value} %`;
      render();
    });
    $("ctrl-ink").addEventListener("input", (e) => {
      state.cfg.ink_protect = Number(e.target.value) / 100.0;
      $("val-ink").textContent = `${e.target.value} %`;
      render();
    });

    $("btn-export").addEventListener("click", runExport3MF);

    // Geometrie, Beispiele & KI-Prompt vom lokalen Server laden
    const [geomResp, samplesResp, styleResp] = await Promise.all([
      fetch("/api/geometry"),
      fetch("/api/samples"),
      fetch("/api/style-info"),
    ]);
    state.geom = await geomResp.json();
    const { samples } = await samplesResp.json();
    const styleInfo = await styleResp.json();
    state.samples = samples;
    state.coverArtPrompt = styleInfo.prompt || "";
    state.hasServerAiKey = Boolean(styleInfo.hasServerKey);
    $("btn-run-ai-style").hidden = !state.hasServerAiKey;
    if (state.hasServerAiKey) {
      $("ai-style-hint").textContent = "Zeichnet dein Foto im kräftigen Cover-Art-Stil (klare Outlines & ruhige Flächen) neu – optimal für den Waben-Druck.";
    } else {
      $("btn-copy-prompt").classList.replace("btn-ai-secondary", "btn-ai-primary");
    }

    buildStagePaths();
    syncExpertSliders();

    // Bildbeispiele rendern
    const grid = $("sample-grid");
    grid.innerHTML = "";
    samples.forEach((s, idx) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "sample-card" + (idx === 0 ? " is-active" : "");
      btn.innerHTML = `
        <img class="sample-thumb" src="${s.image_url}" alt="${s.alt}" loading="lazy" />
        <span class="sample-info">
          <span class="sample-name">${s.title}</span>
          <span class="sample-sub">${s.subtitle}</span>
        </span>
      `;
      btn.addEventListener("click", () => {
        state.activeSampleId = s.id;
        document.querySelectorAll(".sample-card").forEach((el) => el.classList.remove("is-active"));
        btn.classList.add("is-active");
        loadImageFromUrl(s.image_url, s.title, s.transform, s.transform.fit || "cover", s.preset);
      });
      grid.appendChild(btn);
    });

    // Erstes Beispiel direkt laden
    if (samples.length > 0) {
      const first = samples[0];
      state.activeSampleId = first.id;
      loadImageFromUrl(first.image_url, first.title, first.transform, first.transform.fit || "cover", first.preset);
    }
  }

  init().catch((err) => {
    $("stage-status").textContent = `Das Studio konnte nicht geladen werden. Prüfe die Internetverbindung und lade die Seite neu. (Technisch: ${err.message})`;
  });
})();
