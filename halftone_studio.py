#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Waben-Fächer Studio — Lokaler Web-Server & 3MF-Generator für Bambu Lab A1.

Start:
  python3 halftone_studio.py
  -> http://127.0.0.1:8766/

Verarbeitet alle Bilder 100 % lokal (kein Cloud-Upload, keine externen CDNs).
Nutzt die geprüfte Manifold-3MF-Pipeline aus v2_stencil_fan.py.
"""
import base64
import json
import math
import os
import re
import unicodedata
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np
import shapely
from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

DIR = os.path.dirname(os.path.abspath(__file__))
STUDIO_DIR = os.path.join(DIR, "studio")
EXPORT_DIR = os.path.join(DIR, "projekte", "studio-export")
os.makedirs(EXPORT_DIR, exist_ok=True)

sys.path.insert(0, DIR)
from v2_stencil_fan import (
    P,
    blade_outer_polygon,
    check_manifold,
    extrude_blade_with_interlock,
    extrude_polygon,
    write_3mf,
)
from coupon_schraubverschluss import (
    make_head_cap,
    make_serrated_nut,
    make_serrated_washer,
    make_sleeve_screw,
)

LOCK = threading.Lock()
PORT = int(os.environ.get("STUDIO_PORT", "8766"))

# Feste Motiv-Leinwand für den 1:1-Austausch zwischen Browser und Python-Backend
CANVAS_W = 2200
CANVAS_H = 1260
CANVAS_PIV = (1100.0, 1140.0)
CANVAS_PX_PER_MM = 6.0 * (161.0 / P["outer_radius_mm"])  # ~4.7122 px/mm

# Kuratierte Bildbeispiele (lokal, Public Domain, siehe beispiele/ATTRIBUTION.md)
SAMPLES = [
    {
        "id": "grosse-welle",
        "title": "Die große Welle",
        "subtitle": "Hokusai · Holzschnitt",
        "tag": "Hoher Kontrast",
        "alt": "Holzschnitt Die große Welle vor Kanagawa von Katsushika Hokusai",
        "rel_path": os.path.join("beispiele", "grosse-welle.jpg"),
        "preset": "balanced",
        "transform": {"tx": 0.0, "ty": -14.0, "scale": 1.08, "rot": 0.0, "fit": "cover"},
    },
    {
        "id": "van-gogh",
        "title": "Vincent van Gogh (1887)",
        "subtitle": "Selbstbildnis mit Strohhut",
        "tag": "Feine Graustufen",
        "alt": "Gemaltes Selbstbildnis von Vincent van Gogh mit Strohhut aus dem Jahr 1887",
        "rel_path": os.path.join("beispiele", "van-gogh-1887.jpg"),
        "preset": "portrait",
        "transform": {"tx": 0.0, "ty": -20.0, "scale": 0.66, "rot": 0.0, "fit": "cover"},
    },
]


ALLOWED_THICKNESS = (1.28, 1.44, 1.60)


def _apply_fan_params(num_blades: int, blade_thickness_mm: float):
    n = max(7, min(13, int(num_blades)))
    thick = min(ALLOWED_THICKNESS, key=lambda v: abs(v - float(blade_thickness_mm)))
    P["num_blades"] = n
    P["blade_thickness_mm"] = thick
    P["interlock_pin_h_mm"] = round(thick - 0.24, 2)
    return n, thick


def get_fan_geometry_payload(num_blades: int = 9, blade_thickness_mm: float = 1.44) -> dict:
    """Liefert die exakten Klingen-Konturen in globalen Fächer-Millimetern (Drehpunkt = 0,0)."""
    with LOCK:
        old_n, old_t, old_h = P["num_blades"], P["blade_thickness_mm"], P["interlock_pin_h_mm"]
        try:
            n, thick = _apply_fan_params(num_blades, blade_thickness_mm)
            blades = []
            for i in range(n):
                center_deg = (i - (n - 1) / 2.0) * P["step_angle_deg"]
                outer = blade_outer_polygon(center_deg)
                rad = math.radians(center_deg)
                ca, sa = math.cos(rad), math.sin(rad)

                def to_global(coords):
                    out = []
                    for lx, ly in coords:
                        gx = lx * ca + ly * sa
                        gy = -lx * sa + ly * ca
                        out.append([round(float(gx), 2), round(float(gy), 2)])
                    return out

                blades.append(
                    {
                        "index": i,
                        "label": i + 1,
                        "angle_deg": center_deg,
                        "outer": to_global(outer.exterior.coords),
                    }
                )

            return {
                "num_blades": n,
                "outer_radius_mm": P["outer_radius_mm"],
                "handle_radius_mm": P["handle_radius_mm"],
                "pivot_boss_radius_mm": P["pivot_boss_radius_mm"],
                "pivot_hole_dia_mm": P["pivot_hole_dia_mm"],
                "step_angle_deg": P["step_angle_deg"],
                "blade_span_deg": P["blade_span_deg"],
                "blade_thickness_mm": thick,
                "canvas_w": CANVAS_W,
                "canvas_h": CANVAS_H,
                "canvas_piv": list(CANVAS_PIV),
                "canvas_px_per_mm": CANVAS_PX_PER_MM,
                "blades": blades,
            }
        finally:
            P["num_blades"], P["blade_thickness_mm"], P["interlock_pin_h_mm"] = old_n, old_t, old_h


FAN_GEOMETRY_CACHE = get_fan_geometry_payload()


def make_hex_hole(cx: float, cy: float, flat_to_flat: float, rot_rad: float) -> Polygon:
    r_out = flat_to_flat / math.sqrt(3.0)
    pts = [
        (
            cx + r_out * math.cos(rot_rad + math.radians(30.0 + k * 60.0)),
            cy + r_out * math.sin(rot_rad + math.radians(30.0 + k * 60.0)),
        )
        for k in range(6)
    ]
    return Polygon(pts)


def prepare_luminance_field(motiv_gray: np.ndarray, cfg: dict) -> np.ndarray:
    g = motiv_gray.astype(np.float32) / 255.0
    sc = CANVAS_PX_PER_MM
    pitch = float(cfg["pitch_mm"])
    sigma = 0.26 * pitch * sc
    g_smooth = cv2.GaussianBlur(g, (0, 0), sigma)

    w_ink = float(cfg.get("ink_protect", 0.28))
    if w_ink > 0.01:
        k_r = max(1, int(round(0.22 * pitch * sc)))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k_r + 1, 2 * k_r + 1))
        g_dark = cv2.erode(g, kernel)
        g_dark = cv2.GaussianBlur(g_dark, (0, 0), max(0.8, sigma * 0.45))
        return (1.0 - w_ink) * g_smooth + w_ink * np.minimum(g_smooth, g_dark)
    return g_smooth


def build_blade_2d(blade_idx: int, lum_field: np.ndarray, cfg: dict):
    n = P["num_blades"]
    center_deg = (blade_idx - (n - 1) / 2.0) * P["step_angle_deg"]
    outer = blade_outer_polygon(center_deg)

    pitch = float(cfg["pitch_mm"])
    dmin = float(cfg["min_hole_dia"])
    dmax = float(cfg["max_hole_dia"])
    dc = float(cfg["dark_cutoff"])
    gam = float(cfg["area_gamma"])
    fw = float(cfg.get("frame_width_mm", 1.68))
    ang_g = math.radians(float(cfg.get("angle_grid_deg", 15.0)))

    handle_disk = Point(0.0, 0.0).buffer(P["handle_radius_mm"], resolution=48)
    safe_zone = outer.buffer(-(fw + dmax / 2.0)).difference(handle_disk.buffer(dmax / 2.0))
    if safe_zone.is_empty:
        return outer, center_deg, 0

    rad = math.radians(center_deg)
    ca, sa = math.cos(rad), math.sin(rad)
    ext = np.array(outer.exterior.coords)
    gx_ext = ext[:, 0] * ca + ext[:, 1] * sa
    gy_ext = -ext[:, 0] * sa + ext[:, 1] * ca

    dy = pitch * math.sqrt(3.0) / 2.0
    cg, sg = math.cos(ang_g), math.sin(ang_g)

    ux = gx_ext * cg + gy_ext * sg
    uy = -gx_ext * sg + gy_ext * cg
    j0, j1 = int(math.floor(uy.min() / dy)) - 1, int(math.ceil(uy.max() / dy)) + 1
    i0, i1 = int(math.floor(ux.min() / pitch)) - 1, int(math.ceil(ux.max() / pitch)) + 1

    pts_g = []
    for j in range(j0, j1 + 1):
        y_u = j * dy
        x_off = (pitch * 0.5) if (j % 2) else 0.0
        xs_u = np.arange(i0, i1 + 1) * pitch + x_off
        ys_u = np.full_like(xs_u, y_u)
        gx = xs_u * cg - ys_u * sg
        gy = xs_u * sg + ys_u * cg
        lx = gx * ca - gy * sa
        ly = gx * sa + gy * ca
        pts_g.append(np.column_stack([lx, ly, gx, gy]))

    pts_all = np.vstack(pts_g)
    pts_in = pts_all[shapely.contains_xy(safe_zone, pts_all[:, 0], pts_all[:, 1])]

    holes = []
    if len(pts_in) > 0:
        pvx, pvy = CANVAS_PIV
        sc = CANVAS_PX_PER_MM
        u = (pvx + pts_in[:, 2] * sc).astype(np.float32)
        v = (pvy - pts_in[:, 3] * sc).astype(np.float32)
        L = cv2.remap(
            lum_field,
            u.reshape(-1, 1),
            v.reshape(-1, 1),
            interpolation=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=1.0,
        ).ravel()

        hex_rot = ang_g + rad
        dmin2 = dmin * dmin
        span2 = dmax * dmax - dmin2
        invert = bool(cfg.get("invert", False))
        for (lx, ly, _, _), lv in zip(pts_in, L):
            eff_lv = (1.0 - float(lv)) if invert else float(lv)
            if eff_lv <= dc:
                continue
            un = min(1.0, max(0.0, (eff_lv - dc) / (1.0 - dc)))
            f2f = math.sqrt(dmin2 + span2 * (un ** gam))
            holes.append(make_hex_hole(float(lx), float(ly), f2f, hex_rot))

    if holes:
        final_poly = outer.difference(unary_union(holes)).buffer(0)
    else:
        final_poly = outer

    if final_poly.geom_type == "MultiPolygon":
        final_poly = max(final_poly.geoms, key=lambda g: g.area)
    return final_poly, center_deg, len(holes)


def sanitize_slug(name: str) -> str:
    name = unicodedata.normalize("NFC", name.strip().lower()).translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}))
    slug = re.sub(r"[^a-z0-9_-]+", "-", name).strip("-")
    return slug[:40] or "faecher"


COVER_ART_PROMPT = """Completely redraw the subject(s) from the reference photo as a bold digital graphic-novel cover-art illustration (poster aesthetic, no logos or trademarks):
- Style: Clean, confident, flowing black ink outlines; smooth cel-shaded planes blended with rich, soft painterly gradients; stylized yet unmistakably recognizable faces; crisp dramatic warm rim-lighting on hair, cheeks, and shoulders; bold graphic poster look — NO photographic look, NO film grain, NO noisy texture.
- Likeness & Details: Stay very faithful to the original pose, expression, facial features, skin tones, hairstyle, beard, and clothing.
- Contrast: Strong, clear value separation between bright highlights, smooth midtones, and crisp deep shadow planes.
- Background: Completely uniform, solid flat light-gray (#E0E0E0) background ONLY — no gradients, no scenery, no text, no logos, no extra objects (easy to cut out cleanly).
- Aspect ratio: 4:3, clean framing with breathing room above the head."""


def stylize_with_gemini(image_bytes: bytes, mime_type: str, api_key: str) -> bytes:
    """Ruft die offizielle Gemini Image-Generation-API (gemini-2.5-flash-image) mit dem
    Cover-Art-Prompt und dem Referenzfoto auf und gibt das erzeugte PNG/JPEG zurück.
    """
    model = os.environ.get("GEMINI_IMAGE_MODEL", "gemini-2.5-flash-image")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    body = {
        "contents": [
            {
                "parts": [
                    {"text": COVER_ART_PROMPT},
                    {
                        "inline_data": {
                            "mime_type": mime_type,
                            "data": base64.b64encode(image_bytes).decode("ascii"),
                        }
                    },
                ]
            }
        ],
        "generationConfig": {
            "responseModalities": ["IMAGE"],
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            res = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")[:300]
        raise RuntimeError(f"Gemini API HTTP {e.code}: {err_body}")

    for cand in res.get("candidates", []):
        for part in cand.get("content", {}).get("parts", []):
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                return base64.b64decode(inline["data"])
    raise RuntimeError("Gemini API hat kein Bild zurückgegeben.")


def optimize_for_halftone(bgr: np.ndarray, smooth: float = 0.6, contrast: float = 0.5, clarity: float = 0.4) -> np.ndarray:
    """Optimiert ein Foto lokal & artefaktfrei für den 3D-Druck-Wabenraster (0 €, kein API-Key):
    1. Perzeptive Graustufen (BT.709) für natürliche Hauttöne
    2. Kanten-erhaltende Glättung (Bilateral) -> entfernt Poren & Bildrauschen, behält Augen/Konturen
    3. Auto-Tonwertspreizung (3..97 % Perzentil) + sanftes CLAHE -> volle Waben-Dynamik
    4. Sanfte S-Kurve + Kanten-Klarheit -> Tiefen satt schwarz, Lichter klar, Mitten natürlich
    """
    h, w = bgr.shape[:2]
    max_dim = 1400
    if max(h, w) > max_dim:
        sc = max_dim / float(max(h, w))
        bgr = cv2.resize(bgr, (int(round(w * sc)), int(round(h * sc))), interpolation=cv2.INTER_AREA)

    # 1) BT.709 Luminanz
    b, g, r = cv2.split(bgr.astype(np.float32) / 255.0)
    lum = np.clip(0.2126 * r + 0.7152 * g + 0.0722 * b, 0.0, 1.0)
    u8 = (lum * 255.0).astype(np.uint8)

    # 2) Kanten-erhaltende Glättung (Bilateral, 2 sanfte Durchgänge)
    sm_k = max(0.0, min(1.0, float(smooth)))
    if sm_k > 0.05:
        sigma_c = int(round(18 + 34 * sm_k))
        sigma_s = int(round(6 + 10 * sm_k))
        u8 = cv2.bilateralFilter(u8, d=9, sigmaColor=sigma_c, sigmaSpace=sigma_s)
        if sm_k > 0.45:
            u8 = cv2.bilateralFilter(u8, d=7, sigmaColor=int(sigma_c * 0.75), sigmaSpace=sigma_s)

    # 3) Sanftes lokales Kontrast-Balancing (CLAHE) + Auto-Levels (3..97 % Perzentil)
    clahe = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8))
    u8 = cv2.addWeighted(u8, 0.72, clahe.apply(u8), 0.28, 0)

    f = u8.astype(np.float32) / 255.0
    lo, hi = float(np.percentile(f, 3)), float(np.percentile(f, 97))
    if hi - lo > 0.08:
        f = np.clip((f - lo) / (hi - lo), 0.0, 1.0)

    # 4) Sanfte S-Kurve für klare Trennung zwischen Tiefen (massiv PLA) und Lichtern (große Waben)
    ct_k = max(0.0, min(1.0, float(contrast)))
    if ct_k > 0.02:
        # Smoothstep-Mischung: s(x) = 3x^2 - 2x^3
        s_curve = f * f * (3.0 - 2.0 * f)
        f = (1.0 - 0.85 * ct_k) * f + (0.85 * ct_k) * s_curve

    # 5) Gezielte Kanten-Klarheit (Unsharp Mask auf mittlerer Skala für Augen/Lippen/Umrisse)
    cl_k = max(0.0, min(1.0, float(clarity)))
    if cl_k > 0.02:
        blur = cv2.GaussianBlur(f, (0, 0), 2.4)
        f = np.clip(f + (0.95 * cl_k) * (f - blur), 0.0, 1.0)

    return (f * 255.0).astype(np.uint8)


def export_3mf_from_canvas(motiv_gray: np.ndarray, cfg: dict, base_name: str) -> dict:
    # Sicherheits-Grenzen für Bambu Lab A1 (0.4 mm Düse + Arachne)
    pitch = max(1.45, min(3.50, float(cfg.get("pitch_mm", 1.75))))
    dmin = max(0.55, min(pitch - 0.50, float(cfg.get("min_hole_dia", 0.65))))
    dmax = max(dmin + 0.10, min(pitch - 0.45, float(cfg.get("max_hole_dia", 1.28))))
    safe_cfg = {
        "pitch_mm": pitch,
        "min_hole_dia": dmin,
        "max_hole_dia": dmax,
        "dark_cutoff": max(0.02, min(0.55, float(cfg.get("dark_cutoff", 0.20)))),
        "area_gamma": max(0.60, min(2.40, float(cfg.get("area_gamma", 1.45)))),
        "ink_protect": max(0.0, min(0.65, float(cfg.get("ink_protect", 0.28)))),
        "frame_width_mm": 1.68,
        "angle_grid_deg": float(cfg.get("angle_grid_deg", 15.0)),
        "invert": bool(cfg.get("invert", False)),
    }

    old_n, old_t, old_h = P["num_blades"], P["blade_thickness_mm"], P["interlock_pin_h_mm"]
    try:
        n_blades, b_thick = _apply_fan_params(
            cfg.get("num_blades", 9),
            cfg.get("blade_thickness_mm", 1.44),
        )
        lum_field = prepare_luminance_field(motiv_gray, safe_cfg)
        polys = []
        total_holes = 0
        for i in range(n_blades):
            pg, ang, nh = build_blade_2d(i, lum_field, safe_cfg)
            polys.append((i, ang, pg))
            total_holes += nh

        stamp = time.strftime("%Y%m%d-%H%M%S")
        slug = sanitize_slug(base_name)
        prev_name = f"waben-faecher-{slug}-{stamp}-vorschau.png"

        # 2D-Vorschau speichern (Dunkles Filament vor hellem Grund / Helles Filament vor dunklem Grund)
        scale = 4.5
        W_img, H_img = 1920, 1140
        cx, cy = W_img // 2, H_img - 105
        is_light_fil = safe_cfg["invert"]
        bg_col = (24, 24, 26) if is_light_fil else (246, 248, 252)
        img = np.full((H_img, W_img, 3), bg_col, np.uint8)
        for i, ang, pg in polys:
            rad = math.radians(ang)
            ca, sa = math.cos(rad), math.sin(rad)

            def to_px(coords):
                arr = np.array(coords)
                gx = arr[:, 0] * ca + arr[:, 1] * sa
                gy = -arr[:, 0] * sa + arr[:, 1] * ca
                return np.round(np.column_stack([cx + gx * scale, cy - gy * scale])).astype(np.int32)

            m = np.zeros((H_img, W_img), np.uint8)
            cv2.fillPoly(m, [to_px(pg.exterior.coords)], 255)
            for intr in pg.interiors:
                cv2.fillPoly(m, [to_px(intr.coords)], 0)
            if is_light_fil:
                img[m > 127] = (200, 219, 230) if (i % 2 == 0) else (186, 208, 221)
                cv2.polylines(img, [to_px(pg.exterior.coords)], True, (130, 145, 155), 1, cv2.LINE_AA)
            else:
                shade = 18 + (i % 2) * 7
                img[m > 127] = (shade, shade, shade + 2)
                cv2.polylines(img, [to_px(pg.exterior.coords)], True, (70, 70, 76), 1, cv2.LINE_AA)
        cv2.imwrite(os.path.join(EXPORT_DIR, prev_name), img)

        # 3D-Bauplatten erzeugen (max 5 Klingen pro 256x256 mm Platte)
        n_plates = math.ceil(n_blades / 5.0)
        plates_objs = [[] for _ in range(n_plates)]
        total_tris = 0
        total_vol_mm3 = 0.0
        for i, ang, pg in polys:
            V, T, pg_slot = extrude_blade_with_interlock(i, pg)
            total_tris += len(T)
            total_vol_mm3 += pg_slot.area * b_thick
            p_idx = i // 5
            slot = i % 5
            if slot % 2 == 1:
                V = V.copy()
                V[:, 0] = -V[:, 0]
                V[:, 1] = -V[:, 1]
                tx, ty = 34.0 + slot * 47.0, 224.0
            else:
                tx, ty = 34.0 + slot * 47.0, 31.0
            plates_objs[p_idx].append((f"Klinge_{i+1:02d}", V, T, tx, ty, 0.0))

        # Schraubverschluss auf die letzte Platte legen (Schaftlaenge automatisch passend!)
        smooth_len = max(3.0, n_blades * b_thick - 2.16)
        V_screw, T_screw = make_sleeve_screw(smooth_len_mm=smooth_len, thread_len_mm=6.0)
        err, v_s = check_manifold(V_screw, T_screw, name="Huelsenschraube")
        assert not err
        V_washer, T_washer = make_serrated_washer()
        err, v_w = check_manifold(V_washer, T_washer, name="Rastscheibe_DoppelD_24Z")
        assert not err
        V_nut, T_nut = make_serrated_nut(thread_depth_mm=4.00, clearance_mm=0.18, closed_top=False, top_nub=False)
        err, v_n = check_manifold(V_nut, T_nut, name="Mutter_Offen_Durchgang")
        assert not err
        V_cap, T_cap = make_head_cap()
        err, v_c = check_manifold(V_cap, T_cap, name="Kopf_Abdeckkappe_Linse")
        assert not err
        total_vol_mm3 += 1600.0  # ~1.6 cm3 fuer 4-teiligen Schraubverschluss (~2.0 g PLA)
        est_weight_g = round((total_vol_mm3 / 1000.0) * 1.24)

        last_plate = plates_objs[-1]
        last_plate.append(("Huelsenschraube_Liegend", V_screw, T_screw, 218.0, 44.0, 0.0))
        last_plate.append(("Rastscheibe_DoppelD_24Z", V_washer, T_washer, 232.0, 74.0, 0.0))
        last_plate.append(("Mutter_Offen_Durchgang", V_nut, T_nut, 232.0, 98.0, 0.0))
        last_plate.append(("Kopf_Abdeckkappe_Linse", V_cap, T_cap, 232.0, 122.0, 0.0))

        plates_out = []
        for idx, objs in enumerate(plates_objs):
            p_name = f"waben-faecher-{slug}-{stamp}-platte{idx+1}.3mf"
            p_path = os.path.join(EXPORT_DIR, p_name)
            write_3mf(p_path, objs)
            b_start = idx * 5 + 1
            b_end = min(n_blades, (idx + 1) * 5)
            suffix = " + Schraubverschluss" if idx == len(plates_objs) - 1 else ""
            plates_out.append({
                "name": p_name,
                "label": f"Platte {idx+1} (Klingen {b_start}–{b_end}{suffix})",
                "url": f"/api/download/{p_name}",
                "size_kb": round(os.path.getsize(p_path) / 1024.0, 1),
            })

        return {
            "ok": True,
            "num_blades": n_blades,
            "blade_thickness_mm": b_thick,
            "total_holes": total_holes,
            "total_tris": total_tris,
            "estimated_weight_g": est_weight_g,
            "min_bridge_mm": round(pitch - dmax, 2),
            "plates": plates_out,
            "plate1": plates_out[0],
            "plate2": plates_out[1] if len(plates_out) > 1 else plates_out[0],
            "preview": {
                "name": prev_name,
                "url": f"/api/download/{prev_name}",
            },
        }
    finally:
        P["num_blades"], P["blade_thickness_mm"], P["interlock_pin_h_mm"] = old_n, old_t, old_h


class StudioHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=STUDIO_DIR, **kwargs)

    def log_message(self, format, *args):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def send_json(self, obj, code=200):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def send_bytes(self, data: bytes, ctype: str, filename: str | None = None, code: int = 200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        from urllib.parse import urlparse, parse_qs
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/geometry":
            qs = parse_qs(parsed.query)
            if "num_blades" in qs or "blade_thickness_mm" in qs:
                try:
                    nb = int(qs.get("num_blades", [9])[0])
                except (ValueError, TypeError):
                    nb = 9
                try:
                    bt = float(qs.get("blade_thickness_mm", [1.44])[0])
                except (ValueError, TypeError):
                    bt = 1.44
                return self.send_json(get_fan_geometry_payload(nb, bt))
            return self.send_json(FAN_GEOMETRY_CACHE)

        if path == "/api/style-info":
            return self.send_json(
                {
                    "hasServerKey": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
                    "prompt": COVER_ART_PROMPT,
                }
            )

        if path == "/api/samples":
            available = []
            for s in SAMPLES:
                full = os.path.join(DIR, s["rel_path"])
                if os.path.exists(full):
                    available.append(
                        {
                            "id": s["id"],
                            "title": s["title"],
                            "subtitle": s["subtitle"],
                            "tag": s["tag"],
                            "alt": s["alt"],
                            "preset": s["preset"],
                            "transform": s["transform"],
                            "image_url": f"/api/sample-image/{s['id']}",
                        }
                    )
            return self.send_json({"samples": available})

        if path.startswith("/api/sample-image/"):
            sid = path[len("/api/sample-image/"):]
            match = next((s for s in SAMPLES if s["id"] == sid), None)
            if not match:
                return self.send_json({"error": "Beispiel nicht gefunden"}, 404)
            full = os.path.join(DIR, match["rel_path"])
            if not os.path.exists(full):
                return self.send_json({"error": "Datei fehlt"}, 404)
            ctype = "image/png" if full.lower().endswith(".png") else "image/jpeg"
            with open(full, "rb") as f:
                return self.send_bytes(f.read(), ctype)

        if path.startswith("/api/download/"):
            fname = os.path.basename(path[len("/api/download/"):])
            if not re.match(r"^[a-zA-Z0-9._-]+$", fname):
                return self.send_json({"error": "Ungültiger Dateiname"}, 400)
            full = os.path.join(EXPORT_DIR, fname)
            if not os.path.exists(full):
                return self.send_json({"error": "Export nicht gefunden"}, 404)
            ctype = "model/3mf" if fname.endswith(".3mf") else "image/png"
            with open(full, "rb") as f:
                return self.send_bytes(f.read(), ctype, filename=fname)

        super().do_GET()

    def do_POST(self):
        path = self.path.split("?")[0]
        if path == "/api/stylize":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 25 * 1024 * 1024:
                    return self.send_json({"error": "Ungültige Anfragegröße"}, 400)
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                data_url = payload.get("imageDataUrl", "")
                if "," not in data_url:
                    return self.send_json({"error": "Kein Bild übermittelt"}, 400)
                header, b64_part = data_url.split(",", 1)
                raw = base64.b64decode(b64_part)
                style = payload.get("style", "linocut")

                if style == "cover_art_ai":
                    api_key = (payload.get("apiKey") or os.environ.get("GEMINI_API_KEY", "")).strip()
                    if not api_key:
                        return self.send_json(
                            {
                                "ok": False,
                                "needsApiKey": True,
                                "error": "Bitte Gemini API-Key eintragen oder den Prompt kopieren und das fertige Bild hochladen.",
                            },
                            400,
                        )
                    mime = "image/png" if "image/png" in header else "image/jpeg"
                    gen_bytes = stylize_with_gemini(raw, mime, api_key)
                    out_b64 = base64.b64encode(gen_bytes).decode("ascii")
                    return self.send_json({"ok": True, "imageDataUrl": f"data:image/png;base64,{out_b64}"})

                arr = np.frombuffer(raw, dtype=np.uint8)
                bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
                if bgr is None:
                    return self.send_json({"error": "Bild konnte nicht gelesen werden"}, 400)

                smooth = float(payload.get("smooth", 0.6))
                contrast = float(payload.get("contrast", 0.5))
                clarity = float(payload.get("clarity", 0.4))

                out_gray = optimize_for_halftone(bgr, smooth=smooth, contrast=contrast, clarity=clarity)
                ok, enc = cv2.imencode(".png", out_gray)
                if not ok:
                    return self.send_json({"error": "Kodierung fehlgeschlagen"}, 500)
                b64 = base64.b64encode(enc.tobytes()).decode("ascii")
                return self.send_json({"ok": True, "imageDataUrl": f"data:image/png;base64,{b64}"})
            except Exception as exc:
                return self.send_json({"error": str(exc)}, 500)

        if path == "/api/export-3mf":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 25 * 1024 * 1024:
                    return self.send_json({"error": "Ungültige Anfragegröße"}, 400)
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                data_url = payload.get("imageDataUrl", "")
                if "," not in data_url:
                    return self.send_json({"error": "Kein Bild übermittelt"}, 400)
                raw = base64.b64decode(data_url.split(",", 1)[1])
                arr = np.frombuffer(raw, dtype=np.uint8)
                motiv = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
                if motiv is None:
                    return self.send_json({"error": "Bild konnte nicht gelesen werden"}, 400)
                if motiv.shape != (CANVAS_H, CANVAS_W):
                    motiv = cv2.resize(motiv, (CANVAS_W, CANVAS_H), interpolation=cv2.INTER_AREA)

                cfg = payload.get("config", {})
                name = payload.get("name", "faecher")
                with LOCK:
                    result = export_3mf_from_canvas(motiv, cfg, name)
                return self.send_json(result)
            except Exception as exc:
                return self.send_json({"error": str(exc)}, 500)

        return self.send_json({"error": "Unbekannter Endpunkt"}, 404)


def main():
    server = ThreadingHTTPServer(("127.0.0.1", PORT), StudioHandler)
    print(f"Waben-Fächer Studio läuft auf http://127.0.0.1:{PORT}/", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
