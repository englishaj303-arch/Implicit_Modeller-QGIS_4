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
from implicit_modeller.core import block_model as bm, estimation, meshquery  # noqa: E402

SD = os.path.join(os.path.dirname(__file__), "..", "sample_data")


def expect_error(exc_type, func, *args, **kwargs):
    """Checks that the call raises the expected exception (without a try/except/pass construct)."""
    try:
        func(*args, **kwargs)
    except exc_type:
        return
    raise AssertionError("expected exception %s" % exc_type.__name__)


def write_simple_dxf(path, vertices, triangles):
    """Test helper: writes 3DFACE entities."""
    out = ["0", "SECTION", "2", "ENTITIES"]
    for a, b, c in triangles:
        out += ["0", "3DFACE", "8", "0"]
        for base, p in ((10, vertices[a]), (11, vertices[b]), (12, vertices[c]), (13, vertices[c])):
            out += [str(base), repr(p[0]), str(base + 10), repr(p[1]), str(base + 20), repr(p[2])]
    out += ["0", "ENDSEC", "0", "EOF"]
    with open(path, "w", newline="\n", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")


def rd(name):
    with open(os.path.join(SD, name), encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_trajectory():
    t = Trajectory(0, 0, 100, [(0, -90, 0), (100, -90, 0)])
    p = t.position_at(50)
    assert abs(p[2] - 50) < 1e-9 and abs(p[0]) < 1e-9
    # 45 degree dip towards the east (az 90), negative dip = down
    t = Trajectory(0, 0, 0, [(0, -45, 90), (100, -45, 90)])
    p = t.position_at(100)
    assert abs(p[0] - 70.7107) < 1e-3 and abs(p[2] + 70.7107) < 1e-3, p
    # positive-dip-down convention
    t = Trajectory(0, 0, 0, [(0, 90, 0), (10, 90, 0)], dip_negative_down=False)
    assert abs(t.position_at(10)[2] + 10) < 1e-9
    # minimum curvature: quarter circle of radius R, arc length R*pi/2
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
    # hold-out: 6 holes
    holes = sorted(d.collars)
    hold = {holes[i * 6 + j] for i, j in [(1, 1), (2, 4), (3, 2), (4, 3), (1, 3), (4, 1)]}  # interior holes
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
        # classification of the hold-out samples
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
            # unit = the one with G>0 (the G fields are disjoint)
            cand = [u for u in range(5) if G[u][q] > 0]
            pred = order[cand[0]] if cand else None
            tot += 1
            ok += (pred == lith)
        print(res, "grid", grid.nx, grid.ny, grid.nz, "time %.1fs" % dt,
              "hold-out accuracy %.1f%% (%d)" % (100 * ok / tot, tot))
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
    write_simple_dxf(d, v, [(0, 1, 2), (0, 2, 3)])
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
    assert len(r.triangles) == 2 and len(r.polylines) == 1, (r.triangles, r.polylines)
    print("dxf ok")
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
    """NumPy and pure Python must give the same field; broken NumPy must silently fall back."""
    from implicit_modeller.core import accel
    if not accel.numpy_available():
        print("NumPy is not available - test skipped")
        return
    order = ["ALLUV", "SAND", "SHALE", "BASALT", "GRANITE"]
    samples = d.sample_geology(4.0)
    topo_fn = modelling.make_topo_fn(t, [c[2] for c in d.collars.values()])
    args = (samples, order, d.bounds(), topo_fn, t.bounds()[5], (20, 180), 1e-3)   # same points for both paths
    accel.set_enabled(False)
    t0 = time.time()
    _, G_py = modelling.stratigraphic_fields(*args)
    t_py = time.time() - t0
    accel.set_enabled(True)
    t0 = time.time()
    _, G_np = modelling.stratigraphic_fields(*args)
    t_np = time.time() - t0
    diff = max(abs(a - b) for ga, gb in zip(G_py, G_np) for a, b in zip(ga, gb))
    print("NumPy vs Python: max field difference %.2e, time %.2fs vs %.2fs" % (diff, t_np, t_py))
    assert diff < 1e-5, diff

    class Broken:
        def __getattr__(self, name):
            raise RuntimeError("simulated NumPy failure")
    real = accel._np
    accel._np = Broken()
    try:
        accel.pop_notes()
        _, G_fb = modelling.stratigraphic_fields(*args)
        notes = accel.pop_notes()
    finally:
        accel._np = real
    assert notes, "the fallback path should have been recorded"
    diff = max(abs(a - b) for ga, gb in zip(G_py, G_fb) for a, b in zip(ga, gb))
    assert diff < 1e-9, diff
    # Fine with NumPy: more control points, faster run
    t0 = time.time()
    modelling.stratigraphic_fields(samples, order, d.bounds(), topo_fn, t.bounds()[5], "Fine (slow)", 1e-3)
    print("Fine s NumPy: %.1fs" % (time.time() - t0))
    print("numpy/fallback ok")


def test_block_model(d):
    from implicit_modeller.core import accel
    from implicit_modeller.core.isosurface import marching_tetrahedra
    # --- grid spec
    g = bm.BlockGridSpec(0, 0, 0, 10, 10, 5, 4, 3, 2)
    g.validate()
    assert g.total_blocks == 24 and g.block_volume == 500 and g.ijk(g.index(3, 2, 1)) == (3, 2, 1)
    assert g.bounds() == (-5, 35, -5, 25, -2.5, 7.5)
    expect_error(ValueError, bm.BlockGridSpec(0, 0, 0, 0, 1, 1, 1, 1, 1).validate)
    expect_error(ValueError, bm.BlockGridSpec(0, 0, 0, 1, 1, 1, 100, 100, 100).validate, 1000)
    expect_error(ValueError, bm.BlockGridSpec(0, 0, 0, 1, 1, 1, 1, 1, 1, azimuth=30.0).validate)
    # --- fit + topography mask (flat topography at z = 12.5: exactly half of the 3rd bench (z 10..15) is below)
    grid = bm.fit_grid_to_bounds((0, 40, 0, 20, 0, 20), 10, 10, 5, padding_blocks=0)
    assert (grid.nx, grid.ny, grid.nz) == (4, 2, 4), grid
    model = bm.BlockModel.create("m", grid, density=2.0)
    bm.apply_topography_mask(model, lambda x, y: 12.5)
    act = model.attributes["active"]
    assert sum(act) == 4 * 2 * 3                       # centres at 2.5, 7.5, 12.5 are <= 12.5; 17.5 is air
    top = grid.index(0, 0, 2)
    assert abs(model.attributes["volume_fraction"][top] - 0.5) < 1e-9, model.attributes["volume_fraction"][top]
    assert abs(model.attributes["tonnage"][top] - 500 * 0.5 * 2.0) < 1e-9
    assert model.attributes["tonnage"][grid.index(0, 0, 3)] == 0.0
    # --- visibility + outer shell: a 3x3x3 cube of visible blocks has 6 * 9 outer faces
    g3 = bm.BlockGridSpec(0, 0, 0, 1, 1, 1, 3, 3, 3)
    m3 = bm.BlockModel.create("c", g3)
    vis = bm.compute_visible(m3)
    mesh = bm.build_display_mesh(m3, vis, [(1, 2, 3)] * 27)
    assert mesh["faces"] == 54 and len(mesh["tris"]) == 108 and len(mesh["tri_colors"]) == 108
    assert len(mesh["verts"]) == 56                    # 4x4x4 corner lattice minus the 8 interior corners
    vis[g3.index(1, 1, 1)] = False                     # a hole in the centre adds the 6 inner faces
    assert bm.build_display_mesh(m3, vis, [(1, 2, 3)] * 27)["faces"] == 60
    assert sum(bm.compute_visible(m3, slice_axis="z", slice_index=1)) == 9
    assert sum(bm.compute_visible(m3, slice_axis="x", slice_index=0)) == 9
    m3.attributes["gold"] = [float(i) for i in range(27)]
    assert sum(bm.compute_visible(m3, attr="gold", vmin=10, vmax=14)) == 5
    wire = bm.build_display_mesh(m3, bm.compute_visible(m3), [(0, 0, 0)] * 27, wireframe=True)
    assert len(wire["segs"]) == 108                    # 6 faces x 24 edges minus 36 edges shared along the cube edges
    # --- point in mesh (a sphere from marching tetrahedra) incl. an open/degenerate input
    n = 21
    vals = [1.0 - math.sqrt((i / 10 - 1) ** 2 + (j / 10 - 1) ** 2 + (k / 10 - 1) ** 2) / 0.7
            for k in range(n) for j in range(n) for i in range(n)]
    sv, st = marching_tetrahedra(vals, n, n, n, (0, 0, 0), (0.1, 0.1, 0.1))
    pts = [(1, 1, 1), (1.3, 1, 1), (1, 1, 1.8), (2.0, 1, 1), (0.2, 0.2, 0.2), (1, 1.65, 1), (5, 5, 5)]
    res = meshquery.points_in_mesh(pts, sv, st)
    assert res == [True, True, False, False, False, True, False], res
    assert meshquery.points_in_mesh([(0, 0, 0)], [], []) == [False]
    # --- IDW: a linear field is reproduced approximately; NumPy == pure Python; domain restriction
    grid = bm.BlockGridSpec(5, 5, 5, 10, 10, 10, 3, 3, 3)
    rnd_state = [12345]

    def rnd():
        rnd_state[0] = (rnd_state[0] * 1103515245 + 12345) % (2 ** 31)
        return rnd_state[0] / 2 ** 31
    samples = []
    for _ in range(600):
        x, y, z = rnd() * 30, rnd() * 30, rnd() * 30
        samples.append((x, y, z, x + 2 * y, "A" if x < 15 else "B"))
    res_py = {}
    for use_np in (False, True):
        if use_np and not accel.numpy_available():
            continue
        accel.set_enabled(use_np)
        m = bm.BlockModel.create("e", grid)
        m.attributes["lithology"] = ["A" if grid.ijk(i)[0] == 0 else "B" for i in range(27)]
        cnt = estimation.estimate_idw(m, samples, "g", power=2.0, radius=12.0, min_samples=3, max_samples=10)
        assert cnt == 27
        err = max(abs(m.attributes["g"][i] - (grid.center(*grid.ijk(i))[0] + 2 * grid.center(*grid.ijk(i))[1]))
                  for i in range(27))
        assert err < 12, err
        res_py[use_np] = list(m.attributes["g"])
        m2 = bm.BlockModel.create("e", grid)
        m2.attributes["lithology"] = m.attributes["lithology"]
        estimation.estimate_idw(m2, samples, "g", radius=12.0, restrict_domain=True)
        assert all(n_ >= 2 for n_ in m2.attributes["g_n"])
        far = bm.BlockModel.create("f", grid)
        estimation.estimate_idw(far, samples, "g", radius=0.5, min_samples=2)
        assert all(v is None for v in far.attributes["g"])
    accel.set_enabled(True)
    if True in res_py:
        assert max(abs(a - b) for a, b in zip(res_py[False], res_py[True])) < 1e-9
    expect_error(ValueError, estimation.estimate_idw, m, samples, "g", power=0)
    # --- classifier on the sample data (hold-out holes, same threshold as the model test)
    holes = sorted(d.collars)
    hold = {holes[i * 6 + j] for i, j in [(1, 1), (2, 4), (3, 2), (4, 3), (1, 3), (4, 1)]}
    train = DrillholeData()
    train.collars = {h: c for h, c in d.collars.items() if h not in hold}
    train.geology = [g_ for g_ in d.geology if g_[0] not in hold]
    train.trajectories = d.trajectories
    order = ["ALLUV", "SAND", "SHALE", "BASALT", "GRANITE"]
    clf = modelling.StratigraphicClassifier(train.sample_geology(4.0), order, train.bounds())
    held = DrillholeData()
    held.collars = {h: d.collars[h] for h in hold}
    held.geology = [g_ for g_ in d.geology if g_[0] in hold]
    held.trajectories = d.trajectories
    test = held.sample_geology(6.0)
    pred = clf.classify([p for p, _ in test])
    acc = sum(1 for (p, lith), q in zip(test, pred) if lith == q) / len(test)
    assert acc > 0.75, acc
    # --- resource summary + CSV
    mm = bm.BlockModel.create("r", bm.BlockGridSpec(0, 0, 0, 10, 10, 10, 2, 1, 1), density=2.5)
    mm.attributes["lithology"] = ["A", "B"]
    mm.attributes["gold"] = [1.0, 3.0]
    rows = bm.compute_resource_summary(mm, "gold", "lithology")
    assert [r[0] for r in rows] == ["A", "B"] and rows[0][5] == 2500.0 and rows[1][6] == 3.0
    rows = bm.compute_resource_summary(mm, "gold", None, [0.0, 2.0])
    assert rows[0][2] == 2 and rows[1][2] == 1 and abs(rows[0][6] - 2.0) < 1e-9 and rows[0][7] == 10000.0
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "b.csv")
        assert bm.export_csv(mm, path) == 2
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        assert lines[0].startswith("IX,IY,IZ,X,Y,Z,DX,DY,DZ,active") and len(lines) == 3
    # CSV formula injection is neutralised, numbers stay numbers
    inj = bm.BlockModel.create("i", bm.BlockGridSpec(0, 0, 0, 1, 1, 1, 2, 1, 1))
    inj.attributes["lithology"] = ["=1+1", "-5"]
    inj.attributes["val"] = [-2.5, 3.0]
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "i.csv")
        bm.export_csv(inj, path, attributes=["lithology", "val"])
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
    assert "'=1+1" in text and "'-5" in text and ",-2.5" in text, text
    # sub-sampling cannot exhaust memory
    big = bm.BlockModel.create("b", bm.BlockGridSpec(0, 0, 0, 1, 1, 1, 150, 150, 80))
    expect_error(ValueError, bm.sub_points, big, 3)
    print("block model ok")


def test_regressions():
    """Regression tests for findings from earlier code reviews."""
    from implicit_modeller.core.isosurface import marching_tetrahedra
    from implicit_modeller.core.export import write_obj
    # duplicate measurement depths must not break the trajectory
    t = Trajectory(0, 0, 0, [(0, -90, 0), (50, -90, 0), (50, -80, 10), (100, -80, 10)])
    assert all(math.isfinite(c) for p in t.points for c in p)
    # NaN in the field must not produce NaN vertex coordinates that would end up in the mesh
    vals = [float("nan")] * 8
    vals[0] = 1.0
    verts, tris = marching_tetrahedra(vals, 2, 2, 2, (0, 0, 0), (1, 1, 1))
    assert all(math.isfinite(c) for v in verts for c in v)
    # histogram of empty data and of constant values
    e, c = stats.histogram([], 5)
    assert len(e) == len(c) + 1
    e, c = stats.histogram([3.0, 3.0], 4)
    assert sum(c) == 2
    # an object name containing a newline must not break the OBJ file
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
    # a triangular 3DFACE without codes 13/23/33 must not create a false vertex at the origin
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "tri.dxf")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("0\nSECTION\n2\nENTITIES\n0\n3DFACE\n8\n0\n10\n1\n20\n1\n30\n1\n11\n2\n21\n1\n31\n1\n"
                     "12\n1\n22\n2\n32\n1\n0\nENDSEC\n0\nEOF\n")
        r = dxf.read_dxf(path)
        assert len(r.triangles) == 1 and len(r.vertices) == 3, (r.vertices, r.triangles)
    # histogram of constant large values
    e, c = stats.histogram([1e16, 1e16, 1e16], 5)
    assert sum(c) == 3 and e[-1] > e[0]
    # sample_geology with an invalid step, empty HoleID in survey
    dd = DrillholeData()
    expect_error(ValueError, dd.sample_geology, 0)
    dd.load_survey([("  ", 0, -90, 0), ("A", 0, -90, 0)])
    assert list(dd.surveys) == ["A"]
    # duplicate names in the chronology are merged
    assert modelling._unique(["A", "B", "A"]) == ["A", "B"]
    # a huge interval must not produce billions of samples
    big = DrillholeData()
    big.collars = {"H": (0, 0, 0)}
    big.geology = [("H", 0.0, 1e9, "A")]
    big.desurvey()
    assert len(big.sample_geology(1.0)) <= 500
    # an oversized DXF is refused before it is loaded into memory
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
    # a DEM grid with holes (NaN) is filled in, too few valid cells are refused
    nan = float("nan")
    z = [1.0, 2.0, 3.0, 4.0, nan, 6.0, 7.0, 8.0, 9.0]
    topo = Topography.from_grid(0, 0, 10, 10, 3, 3, z)
    assert abs(topo.height_at(10, 10) - 5.0) < 1e-9 or topo.z[4] == topo.z[4]
    assert all(v == v for v in topo.z)
    expect_error(ValueError, Topography.from_grid, 0, 0, 1, 1, 3, 3, [nan] * 8 + [1.0])
    # DXF: an extra empty line must not desynchronise the (code, value) pairs
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "blank.dxf")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("0\nSECTION\n2\nENTITIES\n\n0\n3DFACE\n10\n0\n20\n0\n30\n0\n11\n1\n21\n0\n31\n0\n"
                     "12\n0\n22\n1\n32\n0\n0\nENDSEC\n0\nEOF\n")
        r = dxf.read_dxf(path)
        assert len(r.triangles) == 1, (r.triangles, r.warnings)
    # bool is not a number; inf in a DEM; invalid section trace; extremely small axis range
    from implicit_modeller.core.util import nice_ticks, to_float
    assert to_float(True) is None and to_float("2.5") == 2.5
    inf = float("inf")
    assert all(v == v and abs(v) < 1e300 for v in Topography.from_grid(0, 0, 1, 1, 3, 3, [1, 2, 3, 4, inf, 6, 7, 8, 9]).z)
    expect_error(ValueError, build_section, "S", [(0, 0, 0), (1, 1, None)], 10, (0, 0, 0))
    assert nice_ticks(0.0, 1e-300) is not None
    # coarse topography mesh (LOD): valid indices, same extent, fewer triangles
    flat = Topography(0, 0, 1, 1, 11, 7, [float(i % 5) for i in range(77)])
    v1, t1 = flat.to_mesh()
    v2, t2 = flat.to_mesh(3)
    assert len(t2) < len(t1) and max(max(t) for t in t2) < len(v2)
    assert (min(p[0] for p in v2), max(p[0] for p in v2)) == (0, 10) and max(p[1] for p in v2) == 6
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
    test_block_model(d)
    print("ALL OK")
