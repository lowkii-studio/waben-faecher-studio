"""Testset: 100% 3D-gedruckter Schraubverschluss fuer V6-Faecher (O 6.2 mm Bohrung).
Teile (Anycubic PLA Schwarz, Bambu Lab A1, 0.4 mm Duese, 0.16 mm Schichthoehe, 0 Stuetzen):
  - Huelsenschraube V6 (9 Klingen: 10.8 mm glatter Schaft + 6.0 mm Gewinde) & Kurz (3 Klingen)
    mit kompakterem Kopf (9.60 x 4.64 mm), damit die O 14.4 mm Kopfkappe >= 1.26 mm Wandstaerke behaelt.
  - Rastscheibe (Doppel-D, 24er Stirnverzahnung)
  - 3 Muttern-Varianten (alle mit 24er Stirnverzahnung unten):
      1. Geschlossen, 4.80 mm tief, 0.18 mm Spiel (glatte Kuppel = 0 Punkte)
      2. Geschlossen, 4.80 mm tief, 0.12 mm eng (1 Noppe oben auf der Kuppel)
      3. Offene Durchgangsmutter, 4.00 mm hoch, 0.18 mm Spiel (Durchgangsloch)
  - 3 flache Unterlegscheiben mit Zaehl-Kerben am Rand:
      1. 0.48 mm (1 Kerbe), 2. 0.80 mm (2 Kerben), 3. 1.12 mm (3 Kerben)
  - 2 gedruckte Wellenringe (3 Wellen, 1.68 mm Ringbreite):
      1. 1.60 mm Gesamthoehe, 2. 2.24 mm Gesamthoehe
  - Ueberarbeitete Kopf-Abdeckkappe (O 14.4 mm, >= 1.27 mm Wandstaerke an den Ecken)

Aufruf: python3 coupon_schraubverschluss.py
Export: projekte/coupons/coupon-v6b-schraubverschluss-testset.3mf
"""
import os
import math
import numpy as np
from shapely.geometry import Polygon, Point
from shapely.ops import unary_union

from v2_stencil_fan import extrude_polygon, check_manifold, write_3mf

DIR = os.path.dirname(os.path.abspath(__file__))

# === KONSTANTEN (Bambu Lab A1, 0.42 mm Linienbreite, 0.16 mm Schichthoehe) ===
SHAFT_DIA = 5.90        # passt in bestehende O 6.2 mm Bohrung (0.30 mm CAD-Spiel -> ~0.15 mm real)
SHAFT_R = SHAFT_DIA / 2.0
FLAT_H = 4.64           # 29 x 0.16 mm Schichten (symmetrische Abflachung oben/unten)
FLAT_HALF = FLAT_H / 2.0

HEAD_W = 9.60           # kompakterer Kopf -> O 14.4 mm Kappe behaelt >= 1.27 mm Wandstaerke an den Ecken!
HEAD_R = HEAD_W / 2.0

THREAD_PITCH = 1.60     # 10 x 0.16 mm Schichten pro Umdrehung -> sauber im liegenden Druck
THREAD_DEPTH = 0.65     # Kerndurchmesser 5.90 - 1.30 = 4.60 mm (stabil unter Zug)

CAP_DIA = 14.4          # exakt passend zur O 18 mm Nabe
CAP_R = CAP_DIA / 2.0
N_TEETH = 24            # Stirnverzahnung: 15 deg Rastschritt


def _build_grid_tube(r_fn, x_vals, n_theta=72, cap_start=True, cap_end=True, clip_z=None, z_offset=0.0):
    """Erzeugt geschlossenes Dreiecksnetz aus r(x, theta) entlang X-Achse."""
    thetas = np.linspace(0.0, 2.0 * math.pi, n_theta, endpoint=False)
    nx = len(x_vals)
    verts = []
    for x in x_vals:
        for th in thetas:
            r = r_fn(x, th)
            y = r * math.cos(th)
            z = r * math.sin(th)
            if clip_z is not None:
                z = max(-clip_z, min(clip_z, z))
            verts.append([x, y, z + z_offset])

    tris = []
    for ix in range(nx - 1):
        row0 = ix * n_theta
        row1 = (ix + 1) * n_theta
        for it in range(n_theta):
            it2 = (it + 1) % n_theta
            a, b = row0 + it, row0 + it2
            c, d = row1 + it, row1 + it2
            tris.append([a, b, c])
            tris.append([b, d, c])

    if cap_start:
        c_idx = len(verts)
        verts.append([x_vals[0], 0.0, z_offset])
        for it in range(n_theta):
            it2 = (it + 1) % n_theta
            tris.append([c_idx, it2, it])

    if cap_end:
        c_idx = len(verts)
        verts.append([x_vals[-1], 0.0, z_offset])
        row_last = (nx - 1) * n_theta
        for it in range(n_theta):
            it2 = (it + 1) % n_theta
            tris.append([c_idx, row_last + it, row_last + it2])

    return np.array(verts, dtype=np.float64), np.array(tris, dtype=np.int32)


def _thread_profile(phase):
    """Trapezprofil in [0, 1] -> Wert in [0, 1] (0 = Kern, 1 = Spitze)."""
    p = phase % 1.0
    if p < 0.25:
        return 0.0
    elif p < 0.50:
        return (p - 0.25) / 0.25
    elif p < 0.75:
        return 1.0
    else:
        return 1.0 - (p - 0.75) / 0.25


def make_sleeve_screw(smooth_len_mm=10.8, thread_len_mm=6.0):
    """Liegend gedruckte Huelsenschraube (X = Laengsachse, Z = 0..4.64 mm Druckhoehe).
    - Kompakter Kopf: x = 0..2.40 mm, 9.60 x 4.64 mm mit Rastnut & Muenzschlitz
    - Glatter Schaft: O 5.90 mm (abgeflacht auf 4.64 mm)
    - Aussengewinde: M5.9 x 1.60 mm mit Einlauf-Fase am Ende
    """
    head_len = 2.40
    x_thread0 = head_len + smooth_len_mm
    x_end = x_thread0 + thread_len_mm

    xs_shaft = np.concatenate([
        np.array([head_len - 0.20, head_len, x_thread0 - 0.05]),
        np.linspace(x_thread0, x_end, int(round(thread_len_mm / 0.16)) + 1),
    ])

    def r_shaft(x, th):
        if x < x_thread0:
            return SHAFT_R
        phase = (x - x_thread0) / THREAD_PITCH - th / (2.0 * math.pi)
        prof = _thread_profile(phase)
        r = (SHAFT_R - THREAD_DEPTH) + THREAD_DEPTH * prof
        if x < x_thread0 + 0.6:
            t = (x - x_thread0) / 0.6
            r = SHAFT_R * (1.0 - t) + r * t
        elif x > x_end - 0.8:
            t = (x_end - x) / 0.8
            r_tip = SHAFT_R - THREAD_DEPTH * 0.85
            r = r_tip * (1.0 - t) + r * t
        return r

    V_s, T_s = _build_grid_tube(
        r_shaft, xs_shaft, n_theta=64, cap_start=True, cap_end=True,
        clip_z=FLAT_HALF, z_offset=FLAT_HALF
    )

    head_pts = [
        (0.0, -HEAD_R + 0.4),
        (0.4, -HEAD_R),
        (1.0, -HEAD_R),
        (1.15, -HEAD_R + 0.45),   # Rastnut fuer Abdeckkappe
        (1.55, -HEAD_R + 0.45),
        (1.70, -HEAD_R),
        (head_len, -HEAD_R),
        (head_len + 0.20, -SHAFT_R),
        (head_len + 0.20, +SHAFT_R),
        (head_len, +HEAD_R),
        (1.70, +HEAD_R),
        (1.55, +HEAD_R - 0.45),   # Rastnut oben
        (1.15, +HEAD_R - 0.45),
        (1.0, +HEAD_R),
        (0.4, +HEAD_R),
        (0.0, +HEAD_R - 0.4),
        # Muenzschlitz mittig (1.6 mm breit, 1.1 mm tief)
        (0.0, +0.80),
        (1.10, +0.80),
        (1.10, -0.80),
        (0.0, -0.80),
    ]
    head_poly = Polygon(head_pts).buffer(0)
    V_h, T_h = extrude_polygon(head_poly, 0.0, FLAT_H)

    V_all = np.vstack([V_h, V_s])
    T_all = np.vstack([T_h, T_s + len(V_h)])
    return V_all, T_all


def _d_hole():
    hole_circle = Point(0.0, 0.0).buffer(3.05, resolution=48)  # O 6.10 mm
    flat_band = Polygon([(-5.0, -2.42), (5.0, -2.42), (5.0, 2.42), (-5.0, 2.42)])
    return hole_circle.intersection(flat_band)


def make_serrated_washer():
    """Verdrehsichere Rast-Scheibe (O 14.4 mm, 1.12 mm Basis + 0.32 mm 24er Stirnverzahnung)."""
    base_poly = Point(0.0, 0.0).buffer(CAP_R, resolution=64).difference(_d_hole())
    V_base, T_base = extrude_polygon(base_poly, 0.0, 1.12)

    V_list = [V_base]
    T_list = [T_base]
    v_off = len(V_base)

    r_in_t, r_out_t = 4.0, 7.0
    d_th = 2.0 * math.pi / N_TEETH
    for z0, z1, half_frac in [(1.08, 1.28, 0.36), (1.24, 1.44, 0.18)]:
        teeth_polys = []
        for k in range(N_TEETH):
            a0 = k * d_th - d_th * half_frac
            a1 = k * d_th + d_th * half_frac
            pts = [
                (r_in_t * math.cos(a0), r_in_t * math.sin(a0)),
                (r_out_t * math.cos(a0), r_out_t * math.sin(a0)),
                (r_out_t * math.cos(a1), r_out_t * math.sin(a1)),
                (r_in_t * math.cos(a1), r_in_t * math.sin(a1)),
            ]
            teeth_polys.append(Polygon(pts))
        Vt, Tt = extrude_polygon(unary_union(teeth_polys).buffer(0), z0, z1)
        V_list.append(Vt)
        T_list.append(Tt + v_off)
        v_off += len(Vt)

    return np.vstack(V_list), np.vstack(T_list)


def make_flat_washer(thickness_mm=0.80, n_notches=1):
    """Flache Unterlegscheibe (O 14.4 mm, Doppel-D-Loch) mit Zaehl-Kerben am Rand."""
    poly = Point(0.0, 0.0).buffer(CAP_R, resolution=64).difference(_d_hole())
    notches = []
    for k in range(n_notches):
        ang = (k - (n_notches - 1) / 2.0) * math.radians(24.0)
        nx = (CAP_R - 0.1) * math.cos(ang)
        ny = (CAP_R - 0.1) * math.sin(ang)
        notches.append(Point(nx, ny).buffer(0.65, resolution=16))
    if notches:
        poly = poly.difference(unary_union(notches)).buffer(0)
    return extrude_polygon(poly, 0.0, thickness_mm)


def make_wave_ring(total_h_mm=1.60):
    """Gedruckter 3-Wellen-Federring (O 14.4 mm, 1.68 mm = 4x0.42 mm Ringbreite, 0.80 mm Banddicke)."""
    r_in, r_out = 5.52, 7.20  # 1.68 mm Ringbreite
    band_h = 0.80             # 5 x 0.16 mm Schichten
    amp = max(0.32, total_h_mm - band_h)
    n_theta = 96
    thetas = np.linspace(0.0, 2.0 * math.pi, n_theta, endpoint=False)

    verts = []
    # 4 Ringe: (r_in, z_bot), (r_out, z_bot), (r_out, z_top), (r_in, z_top)
    for it, th in enumerate(thetas):
        z_b = amp * 0.5 * (1.0 - math.cos(3.0 * th))
        z_t = z_b + band_h
        c, s = math.cos(th), math.sin(th)
        verts.append([r_in * c, r_in * s, z_b])
        verts.append([r_out * c, r_out * s, z_b])
        verts.append([r_out * c, r_out * s, z_t])
        verts.append([r_in * c, r_in * s, z_t])

    tris = []
    for it in range(n_theta):
        it2 = (it + 1) % n_theta
        b0 = it * 4
        b1 = it2 * 4
        # 4 Seitenflaechen des Ringquerschnitts
        for k in range(4):
            k2 = (k + 1) % 4
            a, b = b0 + k, b0 + k2
            c, d = b1 + k, b1 + k2
            tris.append([a, c, b])
            tris.append([b, c, d])

    return np.array(verts, dtype=np.float64), np.array(tris, dtype=np.int32)


def make_serrated_nut(thread_depth_mm=4.80, clearance_mm=0.18, closed_top=True, top_nub=False):
    """Linsenmutter mit 24er Stirnverzahnung unten, einstellbarer Gewindetiefe & Spiel.
    - closed_top=True: geschlossene Linsenkuppel oben (optional top_nub=True fuer 0.12-mm-Markierung)
    - closed_top=False: offene Durchgangsmutter
    """
    n_theta = 72
    thetas = np.linspace(0.0, 2.0 * math.pi, n_theta, endpoint=False)

    z_t0 = 0.32
    z_t1 = z_t0 + thread_depth_mm
    nz = int(round(thread_depth_mm / 0.16)) + 1
    zs = np.linspace(z_t0, z_t1, nz)

    verts = []
    for z in zs:
        for th in thetas:
            phase = (z - z_t0) / THREAD_PITCH - th / (2.0 * math.pi)
            prof = _thread_profile(phase)
            r_in = (SHAFT_R - THREAD_DEPTH + clearance_mm) + THREAD_DEPTH * prof
            if z < z_t0 + 0.32:
                t = (z - z_t0) / 0.32
                r_in = (SHAFT_R + clearance_mm + 0.20) * (1.0 - t) + r_in * t
            verts.append([r_in * math.cos(th), r_in * math.sin(th), z])

    outer_offset = len(verts)
    for z in zs:
        if closed_top:
            t_dome = max(0.0, (z - (z_t1 - 1.12)) / 1.12)
            r_base = CAP_R - 1.0 * (t_dome ** 1.6)
        else:
            t_dome = 0.0
            r_base = CAP_R
        for th in thetas:
            flute = 0.25 * math.cos(18.0 * th) * (1.0 - 0.7 * t_dome)
            r_out = r_base + flute
            verts.append([r_out * math.cos(th), r_out * math.sin(th), z])

    tris = []
    for iz in range(nz - 1):
        r0 = iz * n_theta
        r1 = (iz + 1) * n_theta
        for it in range(n_theta):
            it2 = (it + 1) % n_theta
            a, b = r0 + it, r0 + it2
            c, d = r1 + it, r1 + it2
            tris.append([a, c, b])
            tris.append([b, c, d])

    for iz in range(nz - 1):
        r0 = outer_offset + iz * n_theta
        r1 = outer_offset + (iz + 1) * n_theta
        for it in range(n_theta):
            it2 = (it + 1) % n_theta
            a, b = r0 + it, r0 + it2
            c, d = r1 + it, r1 + it2
            tris.append([a, b, c])
            tris.append([b, d, c])

    for it in range(n_theta):
        it2 = (it + 1) % n_theta
        ai, bi = it, it2
        ao, bo = outer_offset + it, outer_offset + it2
        tris.append([ai, bi, ao])
        tris.append([bi, bo, ao])

    top_in = (nz - 1) * n_theta
    top_out = outer_offset + (nz - 1) * n_theta
    for it in range(n_theta):
        it2 = (it + 1) % n_theta
        ai, bi = top_in + it, top_in + it2
        ao, bo = top_out + it, top_out + it2
        tris.append([ai, ao, bi])
        tris.append([bi, ao, bo])

    V_list = [np.array(verts, dtype=np.float64)]
    T_list = [np.array(tris, dtype=np.int32)]
    v_off = len(verts)

    if closed_top:
        for m, r_m in enumerate([6.05, 5.25, 4.15, 2.65]):
            z0 = z_t1 + m * 0.16 - 0.04
            z1 = z_t1 + (m + 1) * 0.16
            Vd, Td = extrude_polygon(Point(0.0, 0.0).buffer(r_m, resolution=64), z0, z1)
            V_list.append(Vd)
            T_list.append(Td + v_off)
            v_off += len(Vd)
        if top_nub:
            z_top = z_t1 + 4 * 0.16
            Vn, Tn = extrude_polygon(Point(0.0, 0.0).buffer(1.30, resolution=32), z_top - 0.04, z_top + 0.48)
            V_list.append(Vn)
            T_list.append(Tn + v_off)
            v_off += len(Vn)

    r_in_t, r_out_t = 4.0, 7.0
    d_th = 2.0 * math.pi / N_TEETH
    for z0, z1, half_frac in [(0.16, 0.36, 0.36), (0.00, 0.20, 0.18)]:
        teeth_polys = []
        for k in range(N_TEETH):
            a0 = k * d_th - d_th * half_frac
            a1 = k * d_th + d_th * half_frac
            pts = [
                (r_in_t * math.cos(a0), r_in_t * math.sin(a0)),
                (r_out_t * math.cos(a0), r_out_t * math.sin(a0)),
                (r_out_t * math.cos(a1), r_out_t * math.sin(a1)),
                (r_in_t * math.cos(a1), r_in_t * math.sin(a1)),
            ]
            teeth_polys.append(Polygon(pts))
        Vt, Tt = extrude_polygon(unary_union(teeth_polys).buffer(0), z0, z1)
        V_list.append(Vt)
        T_list.append(Tt + v_off)
        v_off += len(Vt)

    return np.vstack(V_list), np.vstack(T_list)


def make_head_cap():
    """Glatte, geschlossene Linsen-Abdeckkappe (O 14.4 mm) mit >= 1.27 mm Wandstaerke an den Ecken."""
    V_list, T_list = [], []
    v_off = 0

    def add_poly(poly, z0, z1):
        nonlocal v_off
        Vp, Tp = extrude_polygon(poly, z0, z1)
        V_list.append(Vp)
        T_list.append(Tp + v_off)
        v_off += len(Vp)

    # Kompakter Kopf ist 9.60 x 4.64 mm -> Kammer 9.95 x 4.96 mm (Eckenradius ~5.68 mm vs Aussen >= 6.95 mm -> >= 1.27 mm Wand)
    hx = 9.95 / 2.0
    hy = 4.96 / 2.0
    pocket_base = Polygon([(-hx, -hy), (hx, -hy), (hx, hy), (-hx, hy)]).buffer(0.25, join_style=2)
    hx_snap = (HEAD_W - 0.55) / 2.0
    pocket_snap = Polygon([(-hx_snap, -hy), (hx_snap, -hy), (hx_snap, hy), (-hx_snap, hy)]).buffer(0.25, join_style=2)

    add_poly(Point(0.0, 0.0).buffer(CAP_R, resolution=64).difference(pocket_snap), 0.0, 0.96)
    add_poly(Point(0.0, 0.0).buffer(CAP_R - 0.10, resolution=64).difference(pocket_base), 0.92, 1.76)
    add_poly(Point(0.0, 0.0).buffer(CAP_R - 0.25, resolution=64).difference(pocket_base), 1.72, 2.56)

    # Geschlossene Linsenkuppel oben (5 massive Schichten = 0.80 mm)
    for m, r_m in enumerate([6.55, 6.00, 5.20, 4.20, 2.90]):
        z0 = 2.52 + m * 0.16
        z1 = 2.56 + (m + 1) * 0.16
        add_poly(Point(0.0, 0.0).buffer(r_m, resolution=64), z0, z1)

    return np.vstack(V_list), np.vstack(T_list)


def main():
    parts = []

    # Reihe 1 (y = 148): Schrauben + Rastscheibe + Kopfkappe
    V_s_short, T_s_short = make_sleeve_screw(smooth_len_mm=3.2, thread_len_mm=6.0)
    err, _ = check_manifold(V_s_short, T_s_short, name="Huelsenschraube_Kurz_3Klingen")
    assert not err, err
    parts.append(("Huelsenschraube_Kurz_3Klingen", V_s_short, T_s_short, 70.0, 148.0, 0.0))

    V_s_v6, T_s_v6 = make_sleeve_screw(smooth_len_mm=10.8, thread_len_mm=6.0)
    err, _ = check_manifold(V_s_v6, T_s_v6, name="Huelsenschraube_V6_9Klingen")
    assert not err, err
    parts.append(("Huelsenschraube_V6_9Klingen", V_s_v6, T_s_v6, 95.0, 148.0, 0.0))

    V_w, T_w = make_serrated_washer()
    err, _ = check_manifold(V_w, T_w, name="Rastscheibe_DoppelD_24Z")
    assert not err, err
    parts.append(("Rastscheibe_DoppelD_24Z", V_w, T_w, 130.0, 148.0, 0.0))

    V_c, T_c = make_head_cap()
    err, _ = check_manifold(V_c, T_c, name="Kopf_Abdeckkappe_Linse_Stark")
    assert not err, err
    parts.append(("Kopf_Abdeckkappe_Linse_Stark", V_c, T_c, 150.0, 148.0, 0.0))

    # Reihe 2 (y = 125): 3 Muttern-Varianten (links -> rechts)
    nut_specs = [
        ("Mutter_1_Tief48_Spiel018_Glatt", 4.80, 0.18, True, False, 75.0),
        ("Mutter_2_Tief48_Eng012_1Punkt", 4.80, 0.12, True, True, 95.0),
        ("Mutter_3_Offen_Durchgang_018", 4.00, 0.18, False, False, 115.0),
    ]
    for name, td, cl, c_top, nub, x_pos in nut_specs:
        Vn, Tn = make_serrated_nut(thread_depth_mm=td, clearance_mm=cl, closed_top=c_top, top_nub=nub)
        err, _ = check_manifold(Vn, Tn, name=name)
        assert not err, err
        parts.append((name, Vn, Tn, x_pos, 125.0, 0.0))

    # Reihe 3 (y = 102): 3 flache Unterlegscheiben (1/2/3 Kerben) + 2 Wellenringe
    for idx, (th_mm, n_notch) in enumerate([(0.48, 1), (0.80, 2), (1.12, 3)]):
        name = f"Scheibe_{int(round(th_mm*100)):03d}mm_{n_notch}Kerben"
        Vf, Tf = make_flat_washer(thickness_mm=th_mm, n_notches=n_notch)
        err, _ = check_manifold(Vf, Tf, name=name)
        assert not err, err
        parts.append((name, Vf, Tf, 75.0 + idx * 20.0, 102.0, 0.0))

    for idx, h_mm in enumerate([1.60, 2.24]):
        name = f"Wellenring_{int(round(h_mm*100)):03d}mm"
        Vw, Tw = make_wave_ring(total_h_mm=h_mm)
        err, _ = check_manifold(Vw, Tw, name=name)
        assert not err, err
        parts.append((name, Vw, Tw, 138.0 + idx * 20.0, 102.0, 0.0))

    out_dir = os.path.join(DIR, "projekte", "coupons")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "coupon-v6b-schraubverschluss-testset.3mf")
    write_3mf(out_path, parts)
    print(f"OK: {out_path} ({os.path.getsize(out_path)/1024:.1f} KB)")


if __name__ == "__main__":
    main()
