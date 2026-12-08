// SPDX-License-Identifier: GPL-3.0-or-later
// Statische Fassung (GitHub Pages): /api/* wird im Browser von Python (Pyodide) beantwortet.
(() => {
  "use strict";
  const BASE = new URL("pyodide/", document.baseURI).href; // selbst gehostet, kein fremder Server
  const PY = ["halftone_studio.py", "v2_stencil_fan.py", "coupon_schraubverschluss.py", "web_api.py"];
  const SAMPLES = ["grosse-welle.jpg", "van-gogh-1887.jpg"];
  const nativeFetch = window.fetch.bind(window);
  const names = new Map(); // Blob-URL -> Dateiname

  const banner = document.createElement("div");
  banner.setAttribute("role", "status");
  banner.style.cssText = "position:fixed;left:50%;bottom:16px;transform:translateX(-50%);z-index:99;max-width:92vw;padding:10px 16px;border-radius:10px;background:#f2b705;color:#141311;font:600 14px/1.4 system-ui";
  banner.textContent = "Studio wird geladen (einmalig einige Sekunden) …";
  document.body.appendChild(banner);

  const ready = (async () => {
    await new Promise((ok, fail) => {
      const s = Object.assign(document.createElement("script"), { src: BASE + "pyodide.js", onload: ok, onerror: fail });
      document.head.appendChild(s);
    });
    const py = await window.loadPyodide({ indexURL: BASE });
    for (let i = 1; ; i++) { // fehlende Pakete werden beim nächsten Versuch nachgeladen
      try { await py.loadPackage(["numpy", "scipy", "shapely", "opencv-python"]); break; }
      catch (e) { if (i >= 3) throw e; await new Promise((ok) => setTimeout(ok, 500)); }
    }
    py.FS.mkdirTree("/app/beispiele");
    // Einzelne Anfragen scheitern manchmal ("Failed to fetch"): bis zu 3 Versuche, sonst startet das Studio gar nicht
    const get = async (url, tries = 3) => {
      try { const r = await nativeFetch(url); if (!r.ok) throw new Error(`${url}: ${r.status}`); return r; }
      catch (e) { if (tries <= 1) throw e; await new Promise((ok) => setTimeout(ok, 500)); return get(url, tries - 1); }
    };
    const copy = async (url, dest) => py.FS.writeFile(dest, new Uint8Array(await (await get(url)).arrayBuffer()));
    await Promise.all([
      ...PY.map((f) => copy(f, "/app/" + f)),
      ...SAMPLES.map((f) => copy("beispiele/" + f, "/app/beispiele/" + f)),
    ]);
    py.runPython('import sys; sys.path.insert(0, "/app"); import web_api');
    banner.remove();
    return py.pyimport("web_api");
  })();
  ready.catch((e) => { banner.textContent = `Das Studio konnte nicht geladen werden. Prüfe die Internetverbindung und lade die Seite neu. (Technisch: ${e.message})`; });

  // ponytail: Python laeuft im Hauptthread, der Export blockiert die Seite kurz; bei Bedarf in einen Web Worker.
  const call = (api, method, path, body) => {
    const res = api.call(method, path, body);
    const [status, type, data] = res.toJs();
    res.destroy();
    return { status, type, data };
  };
  const toBlobUrl = (api, path) => {
    const { type, data } = call(api, "GET", path, "");
    const url = URL.createObjectURL(new Blob([data], { type }));
    names.set(url, path.split("/").pop());
    return url;
  };

  window.fetch = async (input, init = {}) => {
    if (typeof input !== "string" || !input.startsWith("/api/")) return nativeFetch(input, init);
    const api = await ready;
    await new Promise((r) => setTimeout(r, 30)); // UI darf vorher "wird erzeugt" zeichnen
    const { status, type, data } = call(api, init.method || "GET", input, init.body || "");
    const text = new TextDecoder().decode(data);
    // Datei-Adressen (Beispielbilder, Downloads) gibt es ohne Server nicht: als Blob bereitstellen
    const json = JSON.parse(text, (k, v) => (typeof v === "string" && /^\/api\/(sample-image|download)\//.test(v) ? toBlobUrl(api, v) : v));
    return new Response(JSON.stringify(json), { status, headers: { "Content-Type": type } });
  };

  document.addEventListener("click", (e) => {
    const a = e.target.closest && e.target.closest("a[download]");
    if (a && names.has(a.href)) a.download = names.get(a.href);
  }, true);
})();
