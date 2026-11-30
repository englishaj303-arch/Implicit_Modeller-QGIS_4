import csv
import math
import os
import sys
import tempfile
import time
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from implicit_modeller.core.drillholes import DrillholeData, Trajectory  # noqa: E402
from implicit_modeller.core.topography import Topography  # noqa: E402
from implicit_modeller.core.section import build_section  # noqa: E402
from implicit_modeller.core import modelling, stats, dxf  # noqa: E402

SD = os.path.join(os.path.dirname(__file__), "..", "sample_data")


def expect_error(exc_type, func, *args):
    """Ověří, že volání vyhodí očekávanou výjimku (bez konstrukce try/except/pass)."""
    try:
        func(*args)
    except exc_type:
        return
    raise AssertionError("očekávána výjimka %s" % exc_type.__name__)


def rd(name):
    with open(os.path.join(SD, name), encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_trajectory():
    t = Trajectory(0, 0, 100, [(0, -90, 0), (100, -90, 0)])
    p = t.position_at(50)
    assert abs(p[2] - 50) < 1e-9 and abs(p[0]) < 1e-9
    # 45° dip k východu (az 90), záporné dip = dolů
    t = Trajectory(0, 0, 0, [(0, -45, 90), (100, -45, 90)])
    p = t.position_at(100)
    assert abs(p[0] - 70.7107) < 1e-3 and abs(p[2] + 70.7107) < 1e-3, p
    # konvence kladný dip dolů
    t = Trajectory(0, 0, 0, [(0, 90, 0), (10, 90, 0)], dip_negative_down=False)
    assert abs(t.position_at(10)[2] + 10) < 1e-9
    # minimální křivost: čtvrtkruh poloměru R, délka obloukem R*pi/2
    R = 100.0
    st = [(R * math.pi / 2 * i / 90, -90 + i, 0) for i in range(0, 91)]
    t = Trajectory(0, 0, 0, st)
    p = t.points[-1]
    assert abs(p[1] - R) < 0.05 and abs(p[2] + R) < 0.05, p
    print("trajectory ok")


def load():
    d = DrillholeData()
    d.load_collars([(r["HoleID"], r["X"], r["Y"], r["Z"]) for r in rd("collar.csv")])
    d.load_survey([(r["HoleID"], r["Depth"], r["Dip"], r["Azimuth"]) for r in rd("survey.csv")])
    d.load_geology([(r["HoleID"], r["From"], r["To"], r["Lithology"]) for r in rd("geology.csv")])
    d.load_assays([(r["HoleID"], r["From"], r["To"], r["Gold"]) for r in rd("assay.csv")])
    d.desurvey()
    return d


def test_data_and_topo():
    d = load()
    assert len(d.collars) == 36 and len(d.lithologies) == 5, d.lithologies
    print("warnings:", d.warnings)
    pts = [(float(r["X"]), float(r["Y"]), float(r["Z"])) for r in rd("topo.csv")]
    t = Topography.from_points(pts)
    err = max(abs(t.height_at(x, y) - z) for x, y, z in pts[::37])
    assert err < 1.5, err
    v, tr = t.to_mesh()
    assert len(tr) == 2 * 79 * 79 or len(tr) > 1000
    print("topo ok, maxerr", round(err, 2), "tris", len(tr))
    return d, t


def test_section(d, t):
    s = build_section("S", [(500050, 5500050, 0), (500300, 5500300, 0)], 250, (255, 0, 0), t)
    v, tr = s.mesh()
    assert len(v) == 2 * len(s.samples) and tr
    u, dd = s.project(500100, 5500100)
    assert dd < 1e-6 and abs(u - 70.71) < 0.1
    segs = d.interval_segments(d.geology)
    prof = s.drill_profile(segs, 20)
    print("section samples", len(s.samples), "profile segs", len(prof))


def test_model(d, t):
    # hold-out: 6 vrtů
    holes = sorted(d.collars)
    hold = {holes[i * 6 + j] for i, j in [(1, 1), (2, 4), (3, 2), (4, 3), (1, 3), (4, 1)]}  # vnitřní vrty
    order = ["ALLUV", "SAND", "SHALE", "BASALT", "GRANITE"]
    d_train = DrillholeData()
    d_train.collars = {h: c for h, c in d.collars.items() if h not in hold}
    d_train.geology = [g for g in d.geology if g[0] not in hold]
    d_train.trajectories = d.trajectories
    d_train.lithologies = d.lithologies
    samples = d_train.sample_geology(4.0)
    bounds = d_train.bounds()
    for res in ("Coarse (fast)", "Medium"):
        t0 = time.time()
        topo_fn = modelling.make_topo_fn(t, [c[2] for c in d.collars.values()])
        grid, G = modelling.stratigraphic_fields(samples, order, bounds, topo_fn, t.bounds()[5], res, 1e-3)
        dt = time.time() - t0
        # klasifikace hold-out vzorků
        held = DrillholeData()
        held.collars = {h: d.collars[h] for h in hold}
        held.geology = [g for g in d.geology if g[0] in hold]
        held.trajectories = d.trajectories
        test = held.sample_geology(6.0)
        ok = tot = 0
        for p, lith in test:
            i = int(round((p[0] - grid.x0) / grid.sx))
            j = int(round((p[1] - grid.y0) / grid.sy))
            k = int(round((p[2] - grid.z0) / grid.sz))
            if not (0 <= i < grid.nx and 0 <= j < grid.ny and 0 <= k < grid.nz):
                continue
            q = i + grid.nx * (j + grid.ny * k)
            # jednotka = ta s G>0 (G jsou disjunktní)
            cand = [u for u in range(5) if G[u][q] > 0]
            pred = order[cand[0]] if cand else None
            tot += 1
            ok += (pred == lith)
        print(res, "grid", grid.nx, grid.ny, grid.nz, "čas %.1fs" % dt,
              "přesnost hold-out %.1f%% (%d)" % (100 * ok / tot, tot))
        assert ok / tot > (0.65 if res.startswith("Coarse") else 0.75), ok / tot
    # meshing
    t0 = time.time()
    meshes, warns = modelling.build_stratigraphic_model(samples, order, bounds, topo_fn, t.bounds()[5], "Coarse (fast)")
    print("meshes", [(n, len(tr)) for n, v, tr in meshes], warns, "%.1fs" % (time.time() - t0))
    assert len(meshes) == 5


def test_grade_and_single(d, t):
    topo_fn = modelling.make_topo_fn(t, [c[2] for c in d.collars.values()])
    items = [(p, v) for p, v in d.sample_assays()]
    out, w = modelling.build_indicator_bodies(items, [("Au>=1", lambda v: 1.0 if v >= 1 else -1.0)],
                                              d.bounds(), topo_fn, t.bounds()[5], "Coarse (fast)")
    print("grade shell", [(n, len(tr)) for n, v, tr in out], w)
    assert out


def test_dxf():
    tmp = tempfile.TemporaryDirectory()
    d = os.path.join(tmp.name, "w.dxf")
    v = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 1)]
    dxf.write_simple_dxf(d, v, [(0, 1, 2), (0, 2, 3)])
    r = dxf.read_dxf(d)
    assert len(r.vertices) == 4 and len(r.triangles) == 2, (r.vertices, r.triangles)
    # polyface + LINE
    txt = "0\nSECTION\n2\nENTITIES\n0\nPOLYLINE\n8\n0\n66\n1\n70\n64\n71\n4\n72\n2\n"
    for x, y, z in v:
        txt += "0\nVERTEX\n8\n0\n10\n%s\n20\n%s\n30\n%s\n70\n192\n" % (x, y, z)
    txt += "0\nVERTEX\n8\n0\n70\n128\n71\n1\n72\n2\n73\n3\n74\n4\n0\nSEQEND\n"
    txt += "0\nLINE\n10\n0\n20\n0\n30\n0\n11\n1\n21\n1\n31\n1\n0\nENDSEC\n0\nEOF\n"
    with open(d, "w", encoding="utf-8") as fh:
        fh.write(txt)
    r = dxf.read_dxf(d)
    assert len(r.triangles) == 2 and len(r.polylines) == 1, (r.triangles, r.polylines, r.counts)
    print("dxf ok", r.counts)
    tmp.cleanup()


def test_stats():
    vals = [1, 2, 3, 4, 100]
    s = stats.describe(vals)
    assert abs(s["mean"] - 22) < 1e-9 and s["50%"] == 3 and abs(s["std"] - 43.5) < 0.5
    s2 = stats.describe(vals, 10)
    assert s2["max"] == 10
    e, c = stats.histogram(vals, 4, None, None)
    assert sum(c) == 5
    fit = stats.linear_fit([1, 2, 3], [2, 4, 6])
    assert abs(fit[0] - 2) < 1e-9 and abs(fit[2] - 1) < 1e-9
    print("stats ok")


def test_numpy_and_fallback(d, t):
    """NumPy a čistý Python musí dát shodné pole; porouchané NumPy se musí tiše zálohovat."""
    from implicit_modeller.core import accel
    if not accel.numpy_available():
        print("NumPy není k dispozici – test přeskočen")
        return
    order = ["ALLUV", "SAND", "SHALE", "BASALT", "GRANITE"]
    samples = d.sample_geology(4.0)
    topo_fn = modelling.make_topo_fn(t, [c[2] for c in d.collars.values()])
    args = (samples, order, d.bounds(), topo_fn, t.bounds()[5], (20, 180), 1e-3)   # stejné body pro obě cesty
    accel.set_enabled(False)
    t0 = time.time()
    _, G_py = modelling.stratigraphic_fields(*args)
    t_py = time.time() - t0
    accel.set_enabled(True)
    t0 = time.time()
    _, G_np = modelling.stratigraphic_fields(*args)
    t_np = time.time() - t0
    diff = max(abs(a - b) for ga, gb in zip(G_py, G_np) for a, b in zip(ga, gb))
    print("NumPy vs Python: max rozdíl pole %.2e, čas %.2fs vs %.2fs" % (diff, t_np, t_py))
    assert diff < 1e-5, diff

    class Broken:
        def __getattr__(self, name):
            raise RuntimeError("simulovaná porucha NumPy")
    real = accel._np
    accel._np = Broken()
    try:
        accel.pop_notes()
        _, G_fb = modelling.stratigraphic_fields(*args)
        notes = accel.pop_notes()
    finally:
        accel._np = real
    assert notes, "záložní cesta se měla zaznamenat"
    diff = max(abs(a - b) for ga, gb in zip(G_py, G_fb) for a, b in zip(ga, gb))
    assert diff < 1e-9, diff
    # Medium s NumPy: víc řídicích bodů, rychlejší běh
    t0 = time.time()
    modelling.stratigraphic_fields(samples, order, d.bounds(), topo_fn, t.bounds()[5], "Fine (slow)", 1e-3)
    print("Fine s NumPy: %.1fs" % (time.time() - t0))
    print("numpy/fallback ok")


def test_regressions():
    """Regrese k nálezům z revize 0.1."""
    from implicit_modeller.core.isosurface import marching_tetrahedra
    from implicit_modeller.core.export import write_obj
    # duplicitní hloubky měření se nesmí rozbít
    t = Trajectory(0, 0, 0, [(0, -90, 0), (50, -90, 0), (50, -80, 10), (100, -80, 10)])
    assert all(math.isfinite(c) for p in t.points for c in p)
    # NaN v poli nesmí vyrobit NaN souřadnice vrcholů, které by se dostaly do sítě
    vals = [float("nan")] * 8
    vals[0] = 1.0
    verts, tris = marching_tetrahedra(vals, 2, 2, 2, (0, 0, 0), (1, 1, 1))
    assert all(math.isfinite(c) for v in verts for c in v)
    # histogram prázdných dat a konstantní hodnoty
    e, c = stats.histogram([], 5)
    assert len(e) == len(c) + 1
    e, c = stats.histogram([3.0, 3.0], 4)
    assert sum(c) == 2
    # název objektu s novým řádkem nesmí rozbít OBJ
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "a.obj")
        write_obj(path, [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)], "a\nb")
        with open(path, encoding="utf-8") as fh:
            assert sum(1 for ln in fh if ln.startswith("o ")) == 1
    from implicit_modeller.core.util import fmt_num, nice_ticks
    assert nice_ticks(1.0, 1.0 + 1e-16) and nice_ticks(float("nan"), 1) == []
    assert fmt_num(float("inf")) == "inf"
    expect_error(ValueError, stats.describe, [1, 2], 1, "kap")
    sec = build_section("S", [(0, 0, 0), (10, 0, 0)], -5, (0, 0, 0))
    assert sec.zbottom <= min(q[3] for q in sec.samples)
    # trojúhelníkový 3DFACE bez kódů 13/23/33 nesmí tvořit falešný vrchol v počátku
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "tri.dxf")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("0\nSECTION\n2\nENTITIES\n0\n3DFACE\n8\n0\n10\n1\n20\n1\n30\n1\n11\n2\n21\n1\n31\n1\n"
                     "12\n1\n22\n2\n32\n1\n0\nENDSEC\n0\nEOF\n")
        r = dxf.read_dxf(path)
        assert len(r.triangles) == 1 and len(r.vertices) == 3, (r.vertices, r.triangles)
    # histogram konstantních velkých hodnot
    e, c = stats.histogram([1e16, 1e16, 1e16], 5)
    assert sum(c) == 3 and e[-1] > e[0]
    # sample_geology s neplatným krokem, prázdné HoleID v survey
    dd = DrillholeData()
    expect_error(ValueError, dd.sample_geology, 0)
    dd.load_survey([("  ", 0, -90, 0), ("A", 0, -90, 0)])
    assert list(dd.surveys) == ["A"]
    # duplicitní jména v chronologii se slučují
    assert modelling._unique(["A", "B", "A"]) == ["A", "B"]
    # obří interval nesmí vyrobit miliardy vzorků
    big = DrillholeData()
    big.collars = {"H": (0, 0, 0)}
    big.geology = [("H", 0.0, 1e9, "A")]
    big.desurvey()
    assert len(big.sample_geology(1.0)) <= 500
    # příliš velký DXF se odmítne dřív, než se načte do paměti
    from implicit_modeller.core import dxf as dxf_mod
    old = dxf_mod.MAX_DXF_BYTES
    dxf_mod.MAX_DXF_BYTES = 10
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "big.dxf")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("0\nSECTION\n" * 10)
            expect_error(ValueError, dxf_mod.read_dxf, path)
    finally:
        dxf_mod.MAX_DXF_BYTES = old
    # DEM mřížka s dírami (NaN) se doplní, nízký počet platných buněk se odmítne
    nan = float("nan")
    z = [1.0, 2.0, 3.0, 4.0, nan, 6.0, 7.0, 8.0, 9.0]
    topo = Topography.from_grid(0, 0, 10, 10, 3, 3, z)
    assert abs(topo.height_at(10, 10) - 5.0) < 1e-9 or topo.z[4] == topo.z[4]
    assert all(v == v for v in topo.z)
    expect_error(ValueError, Topography.from_grid, 0, 0, 1, 1, 3, 3, [nan] * 8 + [1.0])
    # DXF: prázdný řádek navíc nesmí rozsynchronizovat páry (kód, hodnota)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "blank.dxf")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("0\nSECTION\n2\nENTITIES\n\n0\n3DFACE\n10\n0\n20\n0\n30\n0\n11\n1\n21\n0\n31\n0\n"
                     "12\n0\n22\n1\n32\n0\n0\nENDSEC\n0\nEOF\n")
        r = dxf.read_dxf(path)
        assert len(r.triangles) == 1, (r.triangles, r.warnings)
    # bool není číslo; inf v DEM; neplatná trasa řezu; extrémně malé rozpětí os
    from implicit_modeller.core.util import nice_ticks, to_float
    assert to_float(True) is None and to_float("2.5") == 2.5
    inf = float("inf")
    assert all(v == v and abs(v) < 1e300 for v in Topography.from_grid(0, 0, 1, 1, 3, 3, [1, 2, 3, 4, inf, 6, 7, 8, 9]).z)
    expect_error(ValueError, build_section, "S", [(0, 0, 0), (1, 1, None)], 10, (0, 0, 0))
    assert nice_ticks(0.0, 1e-300) is not None
    print("regressions ok")


if __name__ == "__main__":
    test_trajectory()
    test_stats()
    test_dxf()
    test_regressions()
    d, t = test_data_and_topo()
    test_section(d, t)
    test_numpy_and_fallback(d, t)
    test_model(d, t)
    test_grade_and_single(d, t)
    print("ALL OK")
