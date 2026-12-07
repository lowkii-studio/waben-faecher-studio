"""V2 Kompakter Festival-Stencil-Faecher (170 mm, Anycubic PLA Schwarz, 0.4 mm Duese).
Erzeugt:
  1. vorschau-rakete-v2-stencil.png  (2D-Durchbruch-Vorschau aller 9 Klingen)
  2. coupon-v2-raststift.3mf         (15-Min Passungs- & Raststift-Coupon)
  3. fan-rakete-v2.3mf               (kompletter 9-Klingen-Faecher + Raststift/Kappe auf 2 Bauplatten)

Aufruf: python3 v2_stencil_fan.py [vorschau|coupon|3mf|all]
"""
import os, sys, math, zipfile
import numpy as np
import cv2
import shapely
from shapely.geometry import Polygon, MultiPolygon, LineString, Point
from shapely.ops import unary_union
from scipy.ndimage import distance_transform_edt

DIR = os.path.dirname(os.path.abspath(__file__))

# === EINE QUELLE DER WAHRHEIT (V6 Stabil + Geschlossene Linsenkappen, Bambu Lab A1) ===
P = dict(
    outer_radius_mm=205.0,       # + 9 mm Nabenradius = 214.0 mm Gesamtlaenge
    pivot_boss_radius_mm=9.0,    # schlanke Ø 18 mm Nabe
    handle_half_w_mm=8.6,        # 17.2 mm Griff -> >= 3.0 mm massive Seitenstege links & rechts der Nut!
    interlock_track_r_even_mm=34.0,  # Griff-Laufkreis fuer Klingen 1, 3, 5, 7 -> Slot in 2, 4, 6, 8
    interlock_track_r_odd_mm=24.0,   # Griff-Laufkreis fuer Klingen 2, 4, 6, 8 -> Slot in 3, 5, 7, 9
    interlock_pin_angle_deg=6.9,     # symmetrisch +-6.9 deg im Griff (13.8 deg Hub -> 14.0 deg real!)
    interlock_slot_deg=13.8,         # 13.8 deg Langloch -> 14.0 deg real = 0 mm Luecke, ~5.5 mm Ueberlappung!
    interlock_pin_dia_mm=2.0,        # Ø 2.0 mm Mitnehmer-Stift (4.7 Perimeter)
    interlock_slot_w_mm=2.30,        # 2.30 mm Langloch-Breite (0.15 mm Spiel je Seite -> klemmfrei)
    interlock_pin_h_mm=1.20,         # 1.20 mm Stifthoehe fuer 1.44 mm Klingen (0.24 mm Luft zu Klinge i+2)
    interlock_detent_in_mm=0.34,     # Sanfte XY-Wellen-Noppe (~0.14 mm Klick, 0 mm an Anschlaegen)
    handle_radius_mm=58.0,       # geschlossener Griff bis r = 58 mm
    num_blades=9,                # ungerade -> zentrale Klinge mittig
    step_angle_deg=14.0,         # EXAKT synchronisiert mit realer Oeffnung (14.0 deg -> nahtloses Motiv!)
    blade_span_deg=16.0,         # 2.0 deg Ueberlappung (~5.5 mm bei R=180 mm -> garantiert 0 mm Luecke!)
    blade_thickness_mm=1.44,     # 9 x 0.16 mm Schichten (+65 % bruchfester als 1.12 mm, immer noch leicht!)
    frame_width_mm=2.52,         # exakt 6 x 0.42 mm umlaufender Rahmen
    min_bridge_width_mm=1.68,    # exakt 4 x 0.42 mm fuer Stencil-Stege
    min_feature_mm=0.84,         # 2 x 0.42 mm fuer Morphologie
    min_hole_area_mm2=1.2,       # kleinere Loecher schliessen
    pivot_hole_dia_mm=6.2,       # engeres Gleitlager fuer 4.2x4.2 mm Schaft (Diag 5.94 mm -> 0.13 mm Spiel)
    pin_shaft_mm=4.2,            # liegend gedruckter quadratischer Schaft (Diag 5.94 mm -> bricht nie!)
    stack_grip_mm=12.80,         # 9 x 1.44 = 12.96 mm -> straffe 2-Stufen-Ratsche 12.80 / 13.40 mm (+ Kappen 2.24 / 2.56)
    bed_size_mm=256.0,           # Bambu Lab A1 Bauraum
    motiv_path=os.path.join(DIR, "rakete-hund-motiv.png"),
    motiv_piv=(1300.0, 1380.0),
    motiv_px_per_mm=7.65,
    threshold=178,
)


# === 2D-POLYGON -> WASSERDICHTES 3D-MESH (MANIFOLD-GARANTIE) ===
def extrude_polygon(poly, z0, z1):
    """Extrudiert ein beliebiges shapely Polygon/MultiPolygon mit Loechern wasserdicht von z0 bis z1."""
    if poly.is_empty:
        return np.zeros((0, 3)), np.zeros((0, 3), int)
    polys = list(poly.geoms) if poly.geom_type == "MultiPolygon" else [poly]
    all_V, all_T = [], []
    v_off = 0

    for g in polys:
        g = g.buffer(0)
        if g.is_empty or g.area < 1e-4:
            continue
        sub_polys = list(g.geoms) if g.geom_type == "MultiPolygon" else [g]
        for pg in sub_polys:
            cdt = shapely.constrained_delaunay_triangles(pg)
            tris_2d = []
            vmap = {}
            pts_2d = []

            def get_vid(x, y):
                key = (round(float(x), 5), round(float(y), 5))
                if key not in vmap:
                    vmap[key] = len(pts_2d)
                    pts_2d.append((float(x), float(y)))
                return vmap[key]

            for tri in cdt.geoms:
                if tri.area < 1e-6:
                    continue
                coords = list(tri.exterior.coords)[:-1]
                if len(coords) != 3:
                    continue
                a, b, c = (get_vid(x, y) for x, y in coords)
                if a == b or b == c or c == a:
                    continue
                # Sicherstellen: CCW in XY (+Z Normale)
                ax, ay = pts_2d[a]
                bx, by = pts_2d[b]
                cx, cy = pts_2d[c]
                cr = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
                if abs(cr) < 1e-8:
                    continue
                if cr < 0:
                    b, c = c, b
                tris_2d.append((a, b, c))

            if not tris_2d:
                continue

            pts_2d = np.array(pts_2d, dtype=np.float64)
            tris_2d = np.array(tris_2d, dtype=np.int64)
            n = len(pts_2d)

            # Randkanten direkt aus der 2D-Triangulierung: jede gerichtete Kante ohne Gegenkante ist eine Randkante!
            edges = set()
            for a, b, c in tris_2d:
                edges.add((a, b))
                edges.add((b, c))
                edges.add((c, a))
            boundary = [(u, v) for (u, v) in edges if (v, u) not in edges]

            # 3D Vertices: [0..n-1] unten (z0), [n..2n-1] oben (z1)
            V_bot = np.column_stack([pts_2d, np.full(n, z0)])
            V_top = np.column_stack([pts_2d, np.full(n, z1)])
            V = np.vstack([V_bot, V_top])

            # Unten (CW -> -Z), Oben (CCW -> +Z)
            T_bot = tris_2d[:, [0, 2, 1]]
            T_top = tris_2d + n

            # Seitenwaende je Randkante (u -> v ist CCW aussen, CW innen -> Aussennormale zeigt nach aussen!)
            sw = []
            for u, v in boundary:
                sw.append((u, v, v + n))
                sw.append((u, v + n, u + n))
            T_sw = np.array(sw, dtype=np.int64)

            T = np.vstack([T_bot, T_top, T_sw]) + v_off
            all_V.append(V)
            all_T.append(T)
            v_off += len(V)

    return np.vstack(all_V), np.vstack(all_T)


def check_manifold(V, T, expected_vol=None, name="part"):
    """Prueft Wasserdichtheit (Manifold), 0 Nullflaechen und Volumen-Paritaet."""
    err = []
    a, b, c = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    cr = np.cross(b - a, c - a)
    ar = np.linalg.norm(cr, axis=1) / 2.0
    if (ar <= 1e-6).any():
        err.append(f"{(ar <= 1e-6).sum()} Nullflaechen")
    N = len(V)
    D = np.vstack([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    kd = D[:, 0].astype(np.int64) * N + D[:, 1]
    kr = D[:, 1].astype(np.int64) * N + D[:, 0]
    if len(np.unique(kd)) != len(kd):
        err.append("doppelte gerichtete Kante")
    if not np.isin(kd, kr).all():
        err.append("offene Kante (nicht wasserdicht)")
    vol = float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)
    if vol <= 0:
        err.append(f"Volumen {vol:.1f} <= 0")
    if expected_vol is not None and expected_vol > 0:
        rel = abs(vol - expected_vol) / expected_vol
        if rel > 0.005:
            err.append(f"Volumenabweichung {rel*100:.2f}% (Ist {vol:.1f}, Soll {expected_vol:.1f})")
    return err, vol


# === 3MF WRITER (SAUBER FUER BAMBU STUDIO / BAMBU LAB A1) ===
def write_3mf(path, objects):
    """Schreibt eine valide 3MF-Datei aus einer Liste von (name, V, T, tx, ty, tz)."""
    ct_xml = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>
</Types>"""
    rels_xml = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>
</Relationships>"""

    res_lines = []
    build_lines = []
    for idx, (name, V, T, tx, ty, tz) in enumerate(objects, start=1):
        v_str = "\n".join(f'          <vertex x="{x:.4f}" y="{y:.4f}" z="{z:.4f}"/>' for x, y, z in V)
        t_str = "\n".join(f'          <triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in T)
        res_lines.append(f"""    <object id="{idx}" name="{name}" type="model">
      <mesh>
        <vertices>
{v_str}
        </vertices>
        <triangles>
{t_str}
        </triangles>
      </mesh>
    </object>""")
        build_lines.append(
            f'    <item objectid="{idx}" transform="1 0 0 0 1 0 0 0 1 {tx:.4f} {ty:.4f} {tz:.4f}"/>'
        )

    model_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
  <metadata name="Title">Rakete Festival Stencil Fan V2</metadata>
  <resources>
{chr(10).join(res_lines)}
  </resources>
  <build>
{chr(10).join(build_lines)}
  </build>
</model>"""

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", ct_xml)
        zf.writestr("_rels/.rels", rels_xml)
        zf.writestr("3D/3dmodel.model", model_xml)


# === KLINGEN-GEOMETRIE & STENCIL-GENERATOR ===
def blade_outer_polygon(angle_center_deg):
    """Erzeugt den schlanken V5-Aussen-Umriss einer 205-mm-Klinge (Ø 18 mm Nabe + fliessender 15.6 mm Griff + Blueten-Spitze)."""
    r_boss = P["pivot_boss_radius_mm"]
    hw = P["handle_half_w_mm"]
    r_out = P["outer_radius_mm"]
    r_valley = r_out - 24.0
    half_span = math.radians(P["blade_span_deg"] / 2.0)

    boss = Point(0.0, 0.0).buffer(r_boss, resolution=40)
    pts = [(-6.5, 2.0)]
    for r in [14.0, 24.0, 32.0, 42.0, 52.0]:
        x_lin = 6.5 + (hw - 6.5) * min(1.0, (r - 14.0) / 28.0)
        x = max(x_lin, r * math.sin(half_span))
        pts.append((-x, r))
    for r in np.linspace(58.0, r_valley, 16):
        pts.append((-r * math.sin(half_span), r))

    x_e = r_valley * math.sin(half_span)
    y_e = r_valley * math.cos(half_span)
    cx_b = x_e * 0.88
    cy_b = y_e + (r_out - y_e) * 0.64
    for t in np.linspace(0.0, 1.0, 16)[1:]:
        bx = (1 - t) ** 2 * (-x_e) + 2 * (1 - t) * t * (-cx_b)
        by = (1 - t) ** 2 * y_e + 2 * (1 - t) * t * cy_b + t ** 2 * r_out
        pts.append((bx, by))
    for t in np.linspace(0.0, 1.0, 16)[1:]:
        bx = 2 * (1 - t) * t * cx_b + t ** 2 * x_e
        by = (1 - t) ** 2 * r_out + 2 * (1 - t) * t * cy_b + t ** 2 * y_e
        pts.append((bx, by))

    for r in np.linspace(r_valley, 58.0, 16)[1:]:
        pts.append((r * math.sin(half_span), r))
    for r in [52.0, 42.0, 32.0, 24.0, 14.0]:
        x_lin = 6.5 + (hw - 6.5) * min(1.0, (r - 14.0) / 28.0)
        x = max(x_lin, r * math.sin(half_span))
        pts.append((x, r))
    pts.append((6.5, 2.0))

    body = Polygon(pts).buffer(0)
    full = unary_union([boss, body]).buffer(1.6, resolution=16).buffer(-1.6, resolution=16)

    hole = Point(0.0, 0.0).buffer(P["pivot_hole_dia_mm"] / 2.0, resolution=36)
    return full.difference(hole)


def blade_interlock_slot_polygon(blade_idx):
    """V5 Griff-Langloch (13.8 deg bei R=40 / R=29 mm) + XY-Wellen-Rastung (0.84 mm Federzunge oberhalb).
    Der offene 13.8-deg-Endanschlag bleibt 100 % massiv -> 0 mm Luecke, ~5.5 mm gleichmaessige Ueberlappung!
    """
    if blade_idx <= 0:
        return Polygon()
    prev = blade_idx - 1
    r_tr = P["interlock_track_r_even_mm"] if (prev % 2 == 0) else P["interlock_track_r_odd_mm"]
    alpha = P["interlock_pin_angle_deg"]
    step = P["interlock_slot_deg"]
    r_slot = P["interlock_slot_w_mm"] / 2.0

    angs = np.linspace(alpha - step, alpha, 24)
    arc_pts = [(r_tr * math.sin(math.radians(a)), r_tr * math.cos(math.radians(a))) for a in angs]
    slot = LineString(arc_pts).buffer(r_slot, resolution=16, cap_style=1)

    detent_in = P.get("interlock_detent_in_mm", 0.34)
    if detent_in > 0.05:
        bump_ang = alpha - 10.0
        bump_r_circ = 0.55
        r_bump_c = (r_tr + r_slot) + bump_r_circ - detent_in
        bx = r_bump_c * math.sin(math.radians(bump_ang))
        by = r_bump_c * math.cos(math.radians(bump_ang))
        slot = slot.difference(Point(bx, by).buffer(bump_r_circ, resolution=24)).buffer(0)

        # Entlastungsschlitz strikt INNERHALB der Langloch-Breite (bis alpha - 1.2 deg statt +2.0 deg!)
        # -> Null Kerbwirkung am rechten Aussensteg, >= 3.0 mm massive Seitenstege links & rechts,
        #    waehrend die 0.84-mm-Federzunge weiter frei nach oben federt und sauber einrastet!
        r_flex = r_tr + r_slot + 0.84 + 0.325
        flex_angs = np.linspace(alpha - step + 1.5, alpha - 1.0, 22)
        flex_pts = [(r_flex * math.sin(math.radians(a)), r_flex * math.cos(math.radians(a))) for a in flex_angs]
        a_open = math.radians(alpha - 1.0)
        cut_pts = [
            (r_flex * math.sin(a_open), r_flex * math.cos(a_open)),
            ((r_tr + r_slot - 0.15) * math.sin(a_open), (r_tr + r_slot - 0.15) * math.cos(a_open)),
        ]
        flex = unary_union([
            LineString(flex_pts).buffer(0.325, resolution=12, cap_style=1),
            LineString(cut_pts).buffer(0.325, resolution=12, cap_style=1),
        ])
        return unary_union([slot, flex]).buffer(0)
    return slot


def blade_interlock_pin_polygon(blade_idx):
    """V5 Mitnehmer-Stift (Ø 2.0 mm, abwechselnd R=40 / R=29 mm) auf Klingen 1..8."""
    if blade_idx >= P["num_blades"] - 1:
        return Polygon()
    r_tr = P["interlock_track_r_even_mm"] if (blade_idx % 2 == 0) else P["interlock_track_r_odd_mm"]
    a = math.radians(P["interlock_pin_angle_deg"])
    return Point(r_tr * math.sin(a), r_tr * math.cos(a)).buffer(P["interlock_pin_dia_mm"] / 2.0, resolution=24)


def extrude_blade_with_interlock(blade_idx, blade_poly):
    """Schneidet das 15-deg-Langloch aus blade_poly, extrudiert die Klinge (0..1.60 mm) und
    fuegt den Mitnehmer-Stift (1.44..2.95 mm, 1 Schicht ueberlappend fuer maximale Haftung)
    als wasserdicht geprueftes 3D-Mesh hinzu.
    """
    t_blade = P["blade_thickness_mm"]
    slot = blade_interlock_slot_polygon(blade_idx)
    poly_with_slot = blade_poly.difference(slot).buffer(0) if not slot.is_empty else blade_poly
    if poly_with_slot.geom_type == "MultiPolygon":
        poly_with_slot = max(poly_with_slot.geoms, key=lambda g: g.area)

    V_b, T_b = extrude_polygon(poly_with_slot, 0.0, t_blade)
    err, vol_b = check_manifold(V_b, T_b, poly_with_slot.area * t_blade, f"Klinge_{blade_idx+1}")
    assert not err, f"Klinge_{blade_idx+1} FEHLER: {err}"

    pin_poly = blade_interlock_pin_polygon(blade_idx)
    if pin_poly.is_empty:
        return V_b, T_b, poly_with_slot

    z0_pin = t_blade - 0.16  # 1 Schicht (0.16 mm) in die Klinge eingebettet -> perfekte Layer-Bindung
    z1_pin = t_blade + P["interlock_pin_h_mm"]
    V_p, T_p = extrude_polygon(pin_poly, z0_pin, z1_pin)
    err_p, vol_p = check_manifold(V_p, T_p, pin_poly.area * (z1_pin - z0_pin), f"Klinge_{blade_idx+1}_Pin")
    assert not err_p, f"Klinge_{blade_idx+1}_Pin FEHLER: {err_p}"

    V_all = np.vstack([V_b, V_p])
    T_all = np.vstack([T_b, T_p + len(V_b)])
    err_all, _ = check_manifold(V_all, T_all, vol_b + vol_p, f"Klinge_{blade_idx+1}_Komplett")
    assert not err_all, f"Klinge_{blade_idx+1}_Komplett FEHLER: {err_all}"
    return V_all, T_all, poly_with_slot


def build_stencil_blade_2d(blade_idx, motiv_gray):
    """Erzeugt das fertige 2D-Stencil-Polygon fuer Klinge blade_idx (0..num_blades-1) im lokalen Klingensystem (+Y = Spitze)."""
    n = P["num_blades"]
    center_deg = (blade_idx - (n - 1) / 2.0) * P["step_angle_deg"]  # -60 .. +60 deg
    outer = blade_outer_polygon(center_deg)

    # Stencil-Fenster: um frame_width_mm nach innen versetzt, erst ab r >= handle_radius_mm
    handle_disk = Point(0.0, 0.0).buffer(P["handle_radius_mm"], resolution=48)
    stencil_zone = outer.buffer(-P["frame_width_mm"]).difference(handle_disk)
    if stencil_zone.is_empty:
        return outer, center_deg

    # Raster in lokalen Klingenkoordinaten (0.25 mm/px = 4 px/mm) fuer saubere Morphologie & Insel-Verbindung
    px_mm = 4.0
    minx, miny, maxx, maxy = outer.bounds
    pad = 2.0
    x0, y0 = minx - pad, miny - pad
    W = int(math.ceil((maxx - minx + 2 * pad) * px_mm))
    H = int(math.ceil((maxy - miny + 2 * pad) * px_mm))

    yy, xx = np.mgrid[0:H, 0:W]
    lx = x0 + (xx + 0.5) / px_mm
    ly = y0 + (yy + 0.5) / px_mm

    # Lokale Klingen-Maske und Stencil-Zone rastern
    def poly_to_mask(pg):
        m = np.zeros((H, W), np.uint8)
        gs = list(pg.geoms) if pg.geom_type == "MultiPolygon" else [pg]
        for g in gs:
            ext = np.round(np.column_stack([(np.array(g.exterior.coords)[:, 0] - x0) * px_mm,
                                            (np.array(g.exterior.coords)[:, 1] - y0) * px_mm])).astype(np.int32)
            cv2.fillPoly(m, [ext], 255)
            for intr in g.interiors:
                ic = np.round(np.column_stack([(np.array(intr.coords)[:, 0] - x0) * px_mm,
                                               (np.array(intr.coords)[:, 1] - y0) * px_mm])).astype(np.int32)
                cv2.fillPoly(m, [ic], 0)
        return m > 127

    mask_outer = poly_to_mask(outer)
    mask_zone = poly_to_mask(stencil_zone)

    # Lokale Koordinaten (lx, ly) um center_deg ins globale Faecher-System rotieren (+center_deg = nach rechts)
    rad = math.radians(center_deg)
    gx = lx * math.cos(rad) + ly * math.sin(rad)
    gy = -lx * math.sin(rad) + ly * math.cos(rad)

    # Aus motiv_gray abtasten
    pvx, pvy = P["motiv_piv"]
    sc = P["motiv_px_per_mm"]
    u = (pvx + gx * sc).astype(np.float32)
    v = (pvy - gy * sc).astype(np.float32)
    sampled = cv2.remap(motiv_gray, u, v, interpolation=cv2.INTER_LINEAR,
                        borderMode=cv2.BORDER_CONSTANT, borderValue=255)

    # Stencil-Binarisierung: dunkel = solid (True), hell = Durchbruch (False)
    solid_motiv = sampled < P["threshold"]

    # Minimale Wandstaerke erzwingen (Morphological Closing auf solid, dann Opening auf solid)
    k_feat = max(3, int(round(P["min_feature_mm"] * px_mm)) | 1)
    ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_feat, k_feat))
    solid_u8 = (solid_motiv.astype(np.uint8) * 255)
    # Erst duenne schwarze Linien etwas kraeftigen, dann winzige Splitter entfernen
    solid_u8 = cv2.morphologyEx(solid_u8, cv2.MORPH_CLOSE, ker)
    solid_u8 = cv2.morphologyEx(solid_u8, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))

    # Gesamt-Solid: alles im Aussenrahmen/Griff ist IMMER solid; in der Stencil-Zone entscheidet das Motiv
    solid = (mask_outer & (~mask_zone)) | (mask_zone & (solid_u8 > 127))

    # === AUTOMATISCHE BRUECKEN-VERBINDUNG GEGEN SCHWEBENDE INSELN ===
    # Hauptkomponente = die Komponente, die den Griff/Rahmen enthaelt
    bridge_rad_px = max(2, int(round((P["min_bridge_width_mm"] / 2.0) * px_mm)))
    for _ in range(30):
        num_cc, labels, stats, _ = cv2.connectedComponentsWithStats(solid.astype(np.uint8), connectivity=8)
        if num_cc <= 2:
            break  # nur Hintergrund (0) + 1 zusammenhaengende Klinge (1)!
        # Hauptkomponente = groesste Komponente
        main_id = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        main_mask = (labels == main_id)
        # Kleinste / naechste Insel finden und per kuerzester Bruecke an main_mask anbinden
        dist_to_main, nearest_idx = distance_transform_edt(~main_mask, return_indices=True)
        # Alle uebrigen Inseln verbinden
        for cid in range(1, num_cc):
            if cid == main_id:
                continue
            isl = (labels == cid)
            if stats[cid, cv2.CC_STAT_AREA] < 12:
                # Winzige Splitter (< 0.75 mm2) einfach entfernen
                solid[isl] = False
                continue
            ys, xs = np.nonzero(isl)
            dvals = dist_to_main[ys, xs]
            best = int(np.argmin(dvals))
            y1, x1 = int(ys[best]), int(xs[best])
            y2, x2 = int(nearest_idx[0, y1, x1]), int(nearest_idx[1, y1, x1])
            solid_draw = solid.astype(np.uint8) * 255
            cv2.line(solid_draw, (x1, y1), (x2, y2), 255, thickness=2 * bridge_rad_px + 1)
            solid = (solid_draw > 127) & mask_outer

    # Winzige Loecher (< min_hole_area_mm2) schliessen, damit 0.4 mm Duese sauber druckt
    holes_mask = mask_outer & (~solid)
    nh, hlab, hstats, _ = cv2.connectedComponentsWithStats(holes_mask.astype(np.uint8), connectivity=4)
    min_hole_px = P["min_hole_area_mm2"] * (px_mm ** 2)
    cutout_polys = []
    for hid in range(1, nh):
        if hstats[hid, cv2.CC_STAT_AREA] < min_hole_px:
            continue
        hm = (hlab == hid).astype(np.uint8) * 255
        contours, _ = cv2.findContours(hm, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        for cnt in contours:
            if len(cnt) < 6:
                continue
            pts = cnt[:, 0, :].astype(np.float64)
            wx = x0 + (pts[:, 0] + 0.5) / px_mm
            wy = y0 + (pts[:, 1] + 0.5) / px_mm
            pg = Polygon(np.column_stack([wx, wy])).buffer(0).simplify(0.18, preserve_topology=True)
            if pg.is_valid and pg.area >= P["min_hole_area_mm2"]:
                cutout_polys.append(pg)

    if cutout_polys:
        cuts = unary_union(cutout_polys).intersection(stencil_zone)
        final_poly = outer.difference(cuts).buffer(0)
        # Sicherheitscheck: falls durch Simplify doch eine Mini-Insel entstanden ist, nur Hauptpolygon behalten
        if final_poly.geom_type == "MultiPolygon":
            final_poly = max(final_poly.geoms, key=lambda g: g.area)
    else:
        final_poly = outer

    # Kanten minimal glaetten & Pinch-Points (sich beruehrende Loecher) fuer 100% sauberes Manifold aufloesen
    final_poly = final_poly.buffer(0.08, resolution=8).buffer(-0.08, resolution=8)
    final_poly = final_poly.simplify(0.08, preserve_topology=True).buffer(0)
    if final_poly.geom_type == "MultiPolygon":
        final_poly = max(final_poly.geoms, key=lambda g: g.area)
    return final_poly, center_deg


# === LIEGEND GEDRUCKTER BEIDSEITIGER RATSCHENBOLZEN (<1.4 % DEHNUNG -> BRICHT NIE!) & GESCHLOSSENE LINSENKAPPEN ===
def make_snap_pin(grip_mm=None, barb_overhang=0.45, step_mm=0.60):
    """Liegend gedruckter beidseitiger Ratschenbolzen (Schichten laufen laengs, Dehnung 1.37 % < 2.5 % Limit!).
    - t_arm = 1.15 mm (slot_w = 1.90 mm), barb_overhang = 0.45 mm -> 0.325 mm Rastbiss je Seite in 4.45 mm Kappe!
    - Verschwindet komplett IN den geschlossenen Linsenkappen (vorne & hinten schaut NICHTS heraus!).
    """
    if grip_mm is None:
        grip_mm = P["stack_grip_mm"]
    w_shaft = P["pin_shaft_mm"]   # 4.2 mm
    hw = w_shaft / 2.0            # 2.1 mm
    throat_l = 2.24               # exakt 14 x 0.16 mm Schichten (= Linsenkappe Standard)
    barb_l = 1.9                  # kompakt, damit Spitze komplett in geschlossener Linsenkappe verschwindet
    slot_w = 1.90                 # ergibt t_arm = 1.15 mm -> elastisch ohne Bruch!

    x_lb = barb_l
    x_g0 = x_lb + throat_l
    x_g1 = x_g0 + grip_mm
    x_rb1 = x_g1 + throat_l
    x_rb2 = x_rb1 + step_mm
    x_end = x_rb2 + barb_l

    # Federschlitze tief genug fuer < 1.5 % Dehnung (bei kurzem 3-Klingen-Bolzen mittig 2.2 mm Kern lassen)
    max_half = max(3.6, (x_end - 2.4) / 2.0)
    slot_l = min(7.4, max_half)
    slot_r = min(7.4, max_half)

    pts = [
        (0.0, -(slot_w / 2.0)),
        (0.0, -(slot_w / 2.0 + 0.45)),
        (x_lb - 0.35, -(hw + barb_overhang)),
        (x_lb, -(hw + barb_overhang)),
        (x_lb, -hw),
        (x_rb1, -hw),
        (x_rb1, -(hw + barb_overhang)),
        (x_rb1 + 0.35, -(hw + barb_overhang)),
        (x_rb2, -hw),
        (x_rb2, -(hw + barb_overhang)),
        (x_rb2 + 0.35, -(hw + barb_overhang)),
        (x_end, -(slot_w / 2.0 + 0.45)),
        (x_end, -(slot_w / 2.0)),
        (x_end - slot_r, -(slot_w / 2.0)),
        (x_end - slot_r, +(slot_w / 2.0)),
        (x_end, +(slot_w / 2.0)),
        (x_end, +(slot_w / 2.0 + 0.45)),
        (x_rb2 + 0.35, +(hw + barb_overhang)),
        (x_rb2, +(hw + barb_overhang)),
        (x_rb2, +hw),
        (x_rb1 + 0.35, +(hw + barb_overhang)),
        (x_rb1, +(hw + barb_overhang)),
        (x_rb1, +hw),
        (x_lb, +hw),
        (x_lb, +(hw + barb_overhang)),
        (x_lb - 0.35, +(hw + barb_overhang)),
        (0.0, +(slot_w / 2.0 + 0.45)),
        (0.0, +(slot_w / 2.0)),
        (slot_l, +(slot_w / 2.0)),
        (slot_l, -(slot_w / 2.0)),
    ]
    poly = Polygon(pts).buffer(0)
    return extrude_polygon(poly, 0.0, w_shaft), poly.area * w_shaft


def make_locking_cap(throat_w=4.55, h_base=2.24, closed_top=True):
    """Komplett GESCHLOSSENE Linsenkopf-Rastkappe (Ø 14.4 mm, 0 Stuetzen, 100 % Manifold):
    - Unten (z = 0..h_base): rechteckiger Durchgang throat_w x 4.55 mm
    - Mitte (z = h_base..h_base+2.08): innenliegende Ø 6.8 mm Rast-Kammer (Bolzen-Rastnasen klicken innen ein)
    - Oben (z = h_base+2.08..h_base+2.88): 100 % GESCHLOSSENE, glatte Linsenkuppel -> Bolzen schaut NICHT heraus!
    """
    r_out = 7.2  # Ø 14.4 mm
    hw_x = throat_w / 2.0
    hw_y = (P["pin_shaft_mm"] + 0.35) / 2.0
    slot_narrow = Polygon([(-hw_x, -hw_y), (hw_x, -hw_y), (hw_x, hw_y), (-hw_x, hw_y)])
    poly_base = Point(0.0, 0.0).buffer(r_out, resolution=48).difference(slot_narrow)

    V_list, T_list = [], []
    v_off = 0
    vol_tot = 0.0

    def add_ring(poly, z0, z1):
        nonlocal v_off, vol_tot
        Vk, Tk = extrude_polygon(poly, z0, z1)
        V_list.append(Vk)
        T_list.append(Tk + v_off)
        v_off += len(Vk)
        vol_tot += poly.area * (z1 - z0)

    # 1. Unterer Rastkragen (z = 0..h_base)
    add_ring(poly_base, 0.0, h_base)

    # 2. Innenliegende Rast-Kammer (18 Schichten a 0.16 mm = 2.88 mm tief -> genug Platz fuer beide Ratschenstufen 2.70 mm!)
    pocket = Point(0.0, 0.0).buffer(3.40, resolution=40)  # Ø 6.8 mm Kammer (brueckt sauber ohne Stuetzen)
    h_cav = 2.88
    n_cav = 18
    for k in range(1, n_cav + 1):
        t = k / float(n_cav + 6.0)
        r_k = max(4.80, r_out * math.sqrt(max(0.25, 1.0 - t * t * 0.62)))
        ring_poly = Point(0.0, 0.0).buffer(r_k, resolution=48).difference(pocket)
        z0 = h_base + (k - 1) * 0.16 - 0.04
        z1 = h_base + k * 0.16
        add_ring(ring_poly, z0, z1)

    # 3. Geschlossene Linsenkuppel oben (5 massive 0.16-mm-Schichten = 0.80 mm -> 100 % blickdicht & glatt!)
    if closed_top:
        z_roof_start = h_base + h_cav
        for m in range(5):
            r_m = [5.15, 4.75, 4.20, 3.45, 2.40][m]
            z0 = z_roof_start + m * 0.16 - 0.04
            z1 = z_roof_start + (m + 1) * 0.16
            add_ring(Point(0.0, 0.0).buffer(r_m, resolution=48), z0, z1)

    return (np.vstack(V_list), np.vstack(T_list)), vol_tot


# === PASSUNGS-COUPON (~15 MIN, ~6 g PLA) ===
def build_coupon_3mf():
    """Erzeugt coupon-v2-raststift.3mf:
    - 1 Testriegel (1.60 mm dick) mit 4 Bohrungen (6.2, 6.3, 6.4, 6.5 mm) + 3 Steg-Tests (1.26, 1.68, 2.10 mm)
    - 1 Kurz-Raststift (Grip 6.4 mm = 4x Test-Dicke) + 2 Rast-Kappen (eng 4.6 mm & mittel 4.8 mm)
    """
    bar = Polygon([(0, 0), (88, 0), (88, 18), (0, 18)]).buffer(1.5, join_style=2)
    holes = []
    for i, dia in enumerate([6.2, 6.3, 6.4, 6.5]):
        holes.append(Point(12 + i * 16, 9.0).buffer(dia / 2.0, resolution=36))
    # 3 Steg-Schlitze rechts am Riegel (Abstaende 1.26, 1.68, 2.10 mm)
    x_s = 71.0
    for bw in [1.26, 1.68, 2.10]:
        holes.append(Polygon([(x_s, 3.0), (x_s + 2.4, 3.0), (x_s + 2.4, 15.0), (x_s, 15.0)]))
        x_s += 2.4 + bw
    bar_poly = bar.difference(unary_union(holes)).buffer(0)
    V_bar, T_bar = extrude_polygon(bar_poly, 0.0, P["blade_thickness_mm"])
    err, vol = check_manifold(V_bar, T_bar, bar_poly.area * P["blade_thickness_mm"], "coupon_bar")
    assert not err, f"coupon_bar FEHLER: {err}"

    (V_pin, T_pin), vol_pin = make_snap_pin(grip_mm=6.4, barb_overhang=0.65)
    err, _ = check_manifold(V_pin, T_pin, vol_pin, "coupon_pin")
    assert not err, f"coupon_pin FEHLER: {err}"

    (V_c1, T_c1), vol_c1 = make_locking_cap(throat_w=4.6)
    err, _ = check_manifold(V_c1, T_c1, vol_c1, "coupon_cap_46")
    assert not err, f"coupon_cap_46 FEHLER: {err}"

    (V_c2, T_c2), vol_c2 = make_locking_cap(throat_w=4.8)
    err, _ = check_manifold(V_c2, T_c2, vol_c2, "coupon_cap_48")
    assert not err, f"coupon_cap_48 FEHLER: {err}"

    out_path = os.path.join(DIR, "coupon-v2-raststift.3mf")
    write_3mf(out_path, [
        ("Coupon_Bohrungen_62_63_64_65_Stege", V_bar, T_bar, 80.0, 120.0, 0.0),
        ("Coupon_Raststift_Kurz", V_pin, T_pin, 80.0, 95.0, 0.0),
        ("Coupon_Rastkappe_Eng_46", V_c1, T_c1, 118.0, 95.0, 0.0),
        ("Coupon_Rastkappe_Mittel_48", V_c2, T_c2, 138.0, 95.0, 0.0),
    ])
    print(f"OK: {out_path} ({os.path.getsize(out_path)/1024:.1f} KB)")


# === 2D-VORSCHAU & KOMPLETT-3MF ===
def build_fan(write_mesh=True):
    motiv = cv2.imread(P["motiv_path"], cv2.IMREAD_GRAYSCALE)
    if motiv is None:
        sys.exit(f"Motiv nicht gefunden: {P['motiv_path']}")

    polys = []
    for i in range(P["num_blades"]):
        pg, ang = build_stencil_blade_2d(i, motiv)
        polys.append((i, ang, pg))
        print(f"Klinge {i+1}/{P['num_blades']} ({ang:+5.1f} deg): Flaeche={pg.area:6.1f} mm2, Loecher={len(pg.interiors)}")

    # 1. 2D-Vorschau rendern (schwarzes PLA vor hellem Durchlicht-Hintergrund!)
    scale = 4.0  # px/mm
    W_img, H_img = 1360, 820
    cx, cy = W_img // 2, H_img - 75
    # Hintergrund: sanftes helles Festival-Licht (zeigt, was durch die offenen Stencil-Durchbrueche scheint!)
    img = np.full((H_img, W_img, 3), (235, 240, 248), np.uint8)
    # Subtile Klingen-Reihenfolge von links nach rechts zeichnen
    for i, ang, pg in polys:
        rad = math.radians(ang)
        ca, sa = math.cos(rad), math.sin(rad)

        def to_px(coords):
            arr = np.array(coords)
            gx = arr[:, 0] * ca + arr[:, 1] * sa
            gy = -arr[:, 0] * sa + arr[:, 1] * ca
            return np.round(np.column_stack([cx + gx * scale, cy - gy * scale])).astype(np.int32)

        # Jede Klinge als eigene Maske, damit Ueberlappungen realistisch sichtbar sind
        m = np.zeros((H_img, W_img), np.uint8)
        cv2.fillPoly(m, [to_px(pg.exterior.coords)], 255)
        for intr in pg.interiors:
            cv2.fillPoly(m, [to_px(intr.coords)], 0)
        # Schwarzes Anycubic PLA (leicht unterschiedliche Graustufe pro Klinge fuer Kanten-Lesbarkeit)
        shade = 24 + (i % 2) * 10
        img[m > 127] = (shade, shade, shade + 2)
        # Feine helle Kontur fuer Klingen-Grenze
        cv2.polylines(img, [to_px(pg.exterior.coords)], True, (75, 75, 80), 1, cv2.LINE_AA)

    prev_path = os.path.join(DIR, "vorschau-rakete-v2-stencil.png")
    cv2.imwrite(prev_path, img)
    print(f"Vorschau gespeichert: {prev_path}")

    if not write_mesh:
        return

    # 2. 3D-Meshes extrudieren, pruefen und sauber auf 256x256 Bauplatte(n) anordnen
    # 9 Klingen (je ~46 mm breit x 170 mm lang) -> 5 Klingen auf Platte 1 + Stift/Kappen, 4 Klingen auf Platte 2!
    # Alternativ in 2 getrennten 3MF-Dateien (Platte 1 & Platte 2) fuer direktes Drucken auf Bambu Lab A1:
    plate1, plate2 = [], []
    total_tris = 0
    for i, ang, pg in polys:
        V, T = extrude_polygon(pg, 0.0, P["blade_thickness_mm"])
        err, vol = check_manifold(V, T, pg.area * P["blade_thickness_mm"], f"Klinge_{i+1}")
        assert not err, f"Klinge_{i+1} FEHLER: {err}"
        total_tris += len(T)
        # Alternierend um 180 deg gedreht nebeneinander nesten (spart Platz -> 5 Klingen passen locker in 246 mm!)
        if i < 5:
            slot = i
            if slot % 2 == 1:
                V = V.copy()
                V[:, 0] = -V[:, 0]
                V[:, 1] = -V[:, 1]
                tx = 32.0 + slot * 46.0
                ty = 195.0
            else:
                tx = 32.0 + slot * 46.0
                ty = 42.0
            plate1.append((f"Klinge_{i+1:02d}", V, T, tx, ty, 0.0))
        else:
            slot = i - 5
            if slot % 2 == 1:
                V = V.copy()
                V[:, 0] = -V[:, 0]
                V[:, 1] = -V[:, 1]
                tx = 46.0 + slot * 48.0
                ty = 195.0
            else:
                tx = 46.0 + slot * 48.0
                ty = 42.0
            plate2.append((f"Klinge_{i+1:02d}", V, T, tx, ty, 0.0))

    # Schraubverschluss-Set (liegende Huelsenschraube + Rastscheibe + offene Mutter + Kopfkappe) auf Platte 2
    from coupon_schraubverschluss import (
        make_head_cap,
        make_serrated_nut,
        make_serrated_washer,
        make_sleeve_screw,
    )
    smooth_len = max(3.0, P["blade_thickness_mm"] * 9.0 - 2.16)
    V_screw, T_screw = make_sleeve_screw(smooth_len_mm=smooth_len, thread_len_mm=6.0)
    err, _ = check_manifold(V_screw, T_screw, name="Huelsenschraube")
    assert not err, f"Huelsenschraube FEHLER: {err}"
    V_washer, T_washer = make_serrated_washer()
    err, _ = check_manifold(V_washer, T_washer, name="Rastscheibe_DoppelD_24Z")
    assert not err, f"Rastscheibe FEHLER: {err}"
    V_nut, T_nut = make_serrated_nut(thread_depth_mm=4.00, clearance_mm=0.18, closed_top=False, top_nub=False)
    err, _ = check_manifold(V_nut, T_nut, name="Mutter_Offen_Durchgang")
    assert not err, f"Mutter FEHLER: {err}"
    V_cap, T_cap = make_head_cap()
    err, _ = check_manifold(V_cap, T_cap, name="Kopf_Abdeckkappe_Linse")
    assert not err, f"Kopfkappe FEHLER: {err}"

    plate2.append(("Huelsenschraube_V6_Liegend", V_screw, T_screw, 20.0, 224.0, 0.0))
    plate2.append(("Rastscheibe_DoppelD_24Z", V_washer, T_washer, 65.0, 228.0, 0.0))
    plate2.append(("Mutter_Offen_Durchgang", V_nut, T_nut, 88.0, 228.0, 0.0))
    plate2.append(("Kopf_Abdeckkappe_Linse", V_cap, T_cap, 111.0, 228.0, 0.0))

    # Bauraum-Check (alle Teile innerhalb [5, 251] mm!)
    for pl_name, pl in [("Platte 1", plate1), ("Platte 2", plate2)]:
        for name, V, T, tx, ty, tz in pl:
            xs = V[:, 0] + tx
            ys = V[:, 1] + ty
            assert xs.min() >= 5.0 and xs.max() <= 251.0, f"{pl_name} {name} X={xs.min():.1f}..{xs.max():.1f} ausserhalb Bett!"
            assert ys.min() >= 5.0 and ys.max() <= 251.0, f"{pl_name} {name} Y={ys.min():.1f}..{ys.max():.1f} ausserhalb Bett!"

    p1_path = os.path.join(DIR, "fan-rakete-v2-platte1.3mf")
    p2_path = os.path.join(DIR, "fan-rakete-v2-platte2.3mf")
    write_3mf(p1_path, plate1)
    write_3mf(p2_path, plate2)
    print(f"OK: {p1_path} ({os.path.getsize(p1_path)/1024:.1f} KB), {p2_path} ({os.path.getsize(p2_path)/1024:.1f} KB), Gesamt-Dreiecke={total_tris}")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    if mode in ("coupon", "all"):
        build_coupon_3mf()
    if mode in ("vorschau", "3mf", "all"):
        build_fan(write_mesh=(mode in ("3mf", "all")))
