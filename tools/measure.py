"""Fast geometry measurements on STL / STEP files (mm). Replaces ad-hoc probe scripts.

STEP files are tessellated once, solid by solid (build123d import_step -> export_stl), and cached
in $TMPDIR/measure_cache keyed by path + mtime + size + --tol, so repeat calls are fast. Solids stay
separate bodies (overlapping solids are handled as a union where it matters: section, probe, gap).
Everything else works on a trimesh mesh: no build123d booleans, so no multi-minute calls.

    uv run tools/measure.py info   part.stl                    # bbox, volume, watertight, bodies
    uv run tools/measure.py bodies part.stl [--erode 0.2]      # per body + min wall + thin-link check
    uv run tools/measure.py section part.stl --z 5 [--png s.png]   # islands, holes, circle-fit Ø
    uv run tools/measure.py section part.step --x 12.5         # also --y; STEP works everywhere
    uv run tools/measure.py probe  part.stl --axis x --at 10,5 # solid/empty runs along x at y=10,z=5
    uv run tools/measure.py gap    plate.stl case.stl          # overlap volume or min clearance + where
    uv run tools/measure.py tree   part.step                   # STEP labels/children + cylinder Ø list
    ... --json                                                 # machine-readable output on any command

Notes: min wall is ray-based (inward along -normal from sampled surface points; only hits on an
opposing face count, so rays leaving through an adjacent face at an edge are ignored). The thin-link
check voxelizes each body (winding-number fill), erodes it by --erode mm with a distance
transform and counts connected components. Pitch is adaptive to keep the grid <= --voxels.
Negative coordinates work: --at -12.5,3  --x -4
"""

import argparse
import hashlib
import itertools
import json
import sys
import tempfile
import time
import warnings
from pathlib import Path

import numpy as np
import trimesh
from scipy import ndimage
from scipy.spatial import cKDTree

warnings.filterwarnings("ignore", category=RuntimeWarning)  # zero-volume fragments etc.
AX = "xyz"
STEP_EXT = {".step", ".stp"}


# ---------------------------------------------------------------- loading
def load(path, tol=0.01, cache=True) -> trimesh.Trimesh:
    """STL/3MF/OBJ via trimesh. STEP: each solid tessellated separately (export_stl) and stacked
    without merging vertices, so overlapping/touching solids stay separate bodies; cached as .npz."""
    p = Path(path).resolve()
    if p.suffix.lower() == ".3mf":  # Bambu/MakerWorld project files: see tools/meshops.py
        from meshops import read_3mf_parts
        return trimesh.util.concatenate([q["mesh"] for q in read_3mf_parts(p, apply_build=True)])
    if p.suffix.lower() not in STEP_EXT:
        return trimesh.load(p, force="mesh")
    st = p.stat()
    key = hashlib.sha1(f"{p}|{st.st_mtime_ns}|{st.st_size}|{tol}".encode()).hexdigest()[:16]
    out = Path(tempfile.gettempdir()) / "measure_cache" / f"{p.stem}-{key}.npz"
    if not (cache and out.exists()):
        from build123d import export_stl, import_step
        shape = import_step(str(p))
        parts = []
        with tempfile.TemporaryDirectory() as td:
            for i, s in enumerate(shape.solids() or [shape]):
                export_stl(s, f"{td}/{i}.stl", tolerance=tol, angular_tolerance=0.1)
                parts.append(trimesh.load(f"{td}/{i}.stl", force="mesh"))
        m = trimesh.util.concatenate(parts)
        out.parent.mkdir(exist_ok=True)
        np.savez(out.with_suffix(".part.npz"), vertices=m.vertices, faces=m.faces, solids=len(parts))
        out.with_suffix(".part.npz").replace(out)
    z = np.load(out)
    m = trimesh.Trimesh(z["vertices"], z["faces"], process=False)
    m.metadata["step_solids"] = int(z["solids"])
    return m


def face_groups(m):
    """Connected face sets (same as split(only_watertight=False)), largest first, as
    (bodies, fragments); fragments have < 4 triangles (stray faces that cannot enclose volume)."""
    g = trimesh.graph.connected_components(m.face_adjacency, nodes=np.arange(len(m.faces)), min_len=1)
    g = sorted((np.asarray(x) for x in g), key=len, reverse=True)
    return [x for x in g if len(x) >= 4], [x for x in g if len(x) < 4]


# ---------------------------------------------------------------- formatting
def r(x, n=3):
    if isinstance(x, dict):
        return {k: r(v, n) for k, v in x.items()}
    if isinstance(x, (list, tuple, np.ndarray)):
        return [r(v, n) for v in x]
    if isinstance(x, (np.bool_, bool)):
        return bool(x)
    if isinstance(x, (np.integer, int)):
        return int(x)
    if isinstance(x, (np.floating, float)):
        return round(float(x), n)
    return x


def v3(v):
    return "(" + ", ".join(f"{c:.2f}" for c in v) + ")"


def ext(e):
    return " x ".join(f"{c:.2f}" for c in e)


def box(lo, hi):
    return {"min": r(lo), "max": r(hi), "size": r(np.asarray(hi) - np.asarray(lo))}


# ---------------------------------------------------------------- voxels
def grid_for(lo, hi, pitch, budget):
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    p = max(pitch, (np.prod(hi - lo + 2 * pitch) / budget) ** (1 / 3))
    shape = np.ceil((hi - lo) / p).astype(int) + 3
    return lo - p, shape, p


def voxelize(m, lo, shape, p):
    """Winding-number fill of mesh m on the grid (voxel centers lo + (i+.5)p). Robust to
    overlapping solids; columns with unbalanced crossings (open mesh) are left empty."""
    nx, ny, nz = shape
    g0 = lo + 0.5 * p + p * np.array([0.01234, 0.00711, 0.0])  # jitter: avoid rays on edges
    fn = m.face_normals[:, 2] * (1 if m.volume >= 0 else -1)
    keep = np.abs(fn) > 1e-9
    tri, sgn = m.triangles[keep], -np.sign(fn[keep]).astype(np.int16)
    xy = tri[:, :, :2]
    i0 = np.clip(np.ceil((xy[:, :, 0].min(1) - g0[0]) / p), 0, nx).astype(np.int64)
    i1 = np.clip(np.floor((xy[:, :, 0].max(1) - g0[0]) / p), -1, nx - 1).astype(np.int64)
    j0 = np.clip(np.ceil((xy[:, :, 1].min(1) - g0[1]) / p), 0, ny).astype(np.int64)
    j1 = np.clip(np.floor((xy[:, :, 1].max(1) - g0[1]) / p), -1, ny - 1).astype(np.int64)
    ni, nj = np.clip(i1 - i0 + 1, 0, None), np.clip(j1 - j0 + 1, 0, None)
    cnt = ni * nj
    diff = np.zeros((nx, ny, nz + 1), np.int16)
    csum = np.cumsum(cnt)
    start = 0
    while start < len(cnt):
        stop = int(np.searchsorted(csum, (csum[start - 1] if start else 0) + 4_000_000, "right"))
        stop = max(stop, start + 1)
        idx = np.arange(start, stop)
        t = np.repeat(idx, cnt[idx])
        if len(t):
            local = np.arange(len(t)) - np.repeat(np.cumsum(cnt[idx]) - cnt[idx], cnt[idx])
            ii, jj = i0[t] + local // nj[t], j0[t] + local % nj[t]
            P = np.c_[g0[0] + ii * p, g0[1] + jj * p]
            A, B, C = (tri[t, k] for k in range(3))
            cr = lambda u, v: u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
            wa, wb, wc = cr(B[:, :2] - P, C[:, :2] - P), cr(C[:, :2] - P, A[:, :2] - P), cr(A[:, :2] - P, B[:, :2] - P)
            d = wa + wb + wc
            ok = (wa * d >= 0) & (wb * d >= 0) & (wc * d >= 0) & (d != 0)
            z = (wa * A[:, 2] + wb * B[:, 2] + wc * C[:, 2])[ok] / d[ok]
            k = np.clip(np.ceil((z - g0[2]) / p), 0, nz).astype(np.int64)
            np.add.at(diff, (ii[ok], jj[ok], k), sgn[t[ok]])
        start = stop
    bad = diff.sum(axis=2) != 0
    vox = np.cumsum(diff, axis=2, dtype=np.int16)[:, :, :nz] > 0
    vox[bad] = False
    return vox, int(bad.sum())


def vox_box(mask, lo, p):
    idx = np.argwhere(mask)
    return lo + idx.min(0) * p, lo + (idx.max(0) + 1) * p


# ---------------------------------------------------------------- analyses
def first_hits(m, O, D, L, chunk=4000):
    """Distance and triangle of the first hit of each ray within length L (nan/-1 if none).
    Short segments keep rtree candidate lists small (unlike trimesh's full-length rays), so cast
    at growing lengths and only re-cast the rays that have not hit anything yet."""
    dist, hit = np.full(len(O), np.nan), np.full(len(O), -1)
    for seg in sorted({min(L, x) for x in (1.0, 3.0, 8.0, L)}):
        todo = np.flatnonzero(hit < 0)
        dist[todo], hit[todo] = _hits(m, O[todo], D[todo], seg, chunk)
    return dist, hit


def _hits(m, O, D, L, chunk):
    tree, tri = m.triangles_tree, m.triangles
    dist, hit = np.full(len(O), np.nan), np.full(len(O), -1)
    for s0 in range(0, len(O), chunk):
        o, d = O[s0:s0 + chunk], D[s0:s0 + chunk]
        ids, cnt = tree.intersection_v(np.minimum(o, o + d * L), np.maximum(o, o + d * L))
        ids, cnt = ids.astype(np.int64), cnt.astype(np.int64)
        ri = np.repeat(np.arange(len(o)), cnt)
        a, e1, e2 = tri[ids, 0], tri[ids, 1] - tri[ids, 0], tri[ids, 2] - tri[ids, 0]  # Moller-Trumbore
        pv = np.cross(d[ri], e2)
        det = np.einsum("ij,ij->i", e1, pv)
        det = np.where(np.abs(det) < 1e-12, np.nan, det)
        tv = o[ri] - a
        u = np.einsum("ij,ij->i", tv, pv) / det
        qv = np.cross(tv, e1)
        v = np.einsum("ij,ij->i", d[ri], qv) / det
        t = np.einsum("ij,ij->i", e2, qv) / det
        ok = (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 0) & (t <= L)
        ri, t, ids = ri[ok], t[ok], ids[ok]
        order = np.lexsort((t, ri))
        first = order[np.r_[True, ri[order][1:] != ri[order][:-1]]] if len(order) else order
        dist[s0 + ri[first]], hit[s0 + ri[first]] = t[first], ids[first]
    return dist, hit


def wall_thickness(m, n=20000, max_wall=20.0, seed=0):
    """Ray-based wall thickness: from surface points cast inward along -normal to the first hit.
    Only hits on a roughly opposing face count (normals > 60 deg apart): that drops rays that run
    out through an adjacent face at an edge, and boolean micro-slivers."""
    pts, fi = trimesh.sample.sample_surface(m, n, seed=seed)
    if len(m.faces) <= n:
        pts, fi = np.r_[pts, m.triangles_center], np.r_[fi, np.arange(len(m.faces))]
    nrm = m.face_normals[fi] * (1 if m.volume >= 0 else -1)
    d, it = first_hits(m, pts - nrm * 1e-4, -nrm, max_wall)
    d -= 1e-4
    ir = it >= 0
    opp = np.zeros(len(pts))
    opp[ir] = np.einsum("ij,ij->i", nrm[ir], m.face_normals[it[ir]] * (1 if m.volume >= 0 else -1))
    escaped = int(np.isnan(d).sum())  # thicker than max_wall, or open mesh
    zero = int((d < 1e-3).sum())
    edge = int(((d >= 1e-3) & (opp > -0.5)).sum())
    good = (d >= 1e-3) & (opp <= -0.5)
    if not good.any():
        return {"min": None, "escaped_rays": escaped, "max_wall": max_wall}
    order = np.argsort(np.where(good, d, np.inf))[: good.sum()]
    spots = []
    for i in order:  # thinnest distinct spots, >= 2 mm apart
        if all(np.linalg.norm(pts[i] - s["at"]) > 2 for s in spots):
            spots.append({"t": d[i], "at": pts[i], "normal": nrm[i]})
        if len(spots) == 5:
            break
    dg = d[good]
    return r({"min": dg.min(), "p1": np.percentile(dg, 1), "p5": np.percentile(dg, 5), "median": np.median(dg),
              "rays": len(pts), "escaped_rays": escaped, "zero_hits": zero, "edge_hits": edge, "max_wall": max_wall,
              "thinnest": spots})


def thin_links(m, erode, pitch, budget):
    lo, shape, p = grid_for(*m.bounds, pitch, budget)
    vox, bad = voxelize(m, lo, shape, p)
    lab0, n0 = ndimage.label(vox)
    dt = ndimage.distance_transform_edt(vox, sampling=p)
    thr = max(erode + p / 2, 1.01 * p)  # always strip at least one voxel layer
    er = dt > thr
    lab1, n1 = ndimage.label(er)
    sizes = ndimage.sum_labels(er, lab1, np.arange(1, n1 + 1)) if n1 else []
    pieces = []
    for k in np.argsort(sizes)[::-1][:8]:
        a, b = vox_box(lab1 == k + 1, lo, p)
        pieces.append({"voxels": int(sizes[k]), "volume": sizes[k] * p**3, **box(a, b)})
    vanished = n0 - len(set(np.unique(lab0[er])) - {0})
    big = int((np.asarray(sizes) >= 0.01 * vox.sum()).sum()) if n1 else 0
    return r({"major_pieces": big, "pitch": p, "erode": erode, "effective_erode": thr - p / 2, "grid": list(shape),
              "open_columns": bad, "components_before": n0, "components_after": n1,
              "vanished": vanished, "pieces": pieces, "max_inscribed_radius": dt.max() - p / 2})


def circle_fit(xy):
    xy = np.asarray(xy)[:-1] if np.allclose(xy[0], xy[-1]) else np.asarray(xy)
    if len(xy) < 8:
        return None
    A = np.c_[2 * xy, np.ones(len(xy))]
    (cx, cy, c), *_ = np.linalg.lstsq(A, (xy**2).sum(1), rcond=None)
    rad = np.sqrt(c + cx * cx + cy * cy)
    dev = np.abs(np.linalg.norm(xy - [cx, cy], axis=1) - rad).max()
    span = np.ptp(xy, axis=0).max()
    ok = dev < max(0.05, 0.02 * rad) and abs(2 * rad - span) < 0.05 * span + 0.05
    return {"d": 2 * rad, "center": [cx, cy], "max_dev": dev} if ok else None


def ring(poly):
    b = poly.bounds
    out = {"bbox": [b[0], b[1], b[2], b[3]], "w": b[2] - b[0], "h": b[3] - b[1], "area": poly.area,
           "centroid": [poly.centroid.x, poly.centroid.y]}
    cf = circle_fit(np.asarray(poly.exterior.coords))
    if cf:
        out["circle"] = cf
    return out


# ---------------------------------------------------------------- commands
def cmd_info(a):
    m = load(a.file, a.tol, not a.no_cache)
    edges = trimesh.grouping.group_rows(m.edges_sorted, require_count=1)
    _, ecount = np.unique(m.edges_sorted, axis=0, return_counts=True)
    (groups, frags), bodies = face_groups(m), []
    for g in groups[: a.max_bodies]:
        b = m.submesh([g], append=True)
        bodies.append({"faces": len(g), "watertight": b.is_watertight, "volume": b.volume, **box(*b.bounds)})
    return r({"file": str(a.file), "triangles": len(m.faces), "step_solids": m.metadata.get("step_solids"),
              **box(*m.bounds), "volume": m.volume,
              "area": m.area, "watertight": m.is_watertight, "open_edges": len(edges),
              "nonmanifold_edges": int((ecount > 2).sum()), "body_count": len(groups), "bodies": bodies,
              "fragments": [box(*m.submesh([f], append=True).bounds) | {"faces": len(f)} for f in frags]})


def txt_info(d):
    s = [f"{d['file']}  ({d['triangles']} tris)",
         f"size      {ext(d['size'])} mm",
         f"bbox      min {v3(d['min'])}  max {v3(d['max'])}",
         f"volume    {d['volume']:.1f} mm³ ({d['volume'] / 1000:.2f} cm³)   area {d['area']:.1f} mm²",
         (f"watertight {'yes' if d['watertight'] else 'NO'}   open edges {d['open_edges']}   "
          f"non-manifold edges {d['nonmanifold_edges']}"),
         f"bodies    {d['body_count']}"]
    if (d["step_solids"] or 0) > 1:
        s.insert(4, f"          (STEP with {d['step_solids']} solids, meshed separately: volume is the sum, overlaps count twice)")
    for i, b in enumerate(d["bodies"]):
        s.append(f"  #{i:<3} vol {b['volume']:10.1f}  {ext(b['size'])}  min {v3(b['min'])}  max {v3(b['max'])}"
                 f"  {b['faces']} tris{'' if b['watertight'] else '  OPEN'}")
    if d["body_count"] > len(d["bodies"]):
        s.append(f"  ... {d['body_count'] - len(d['bodies'])} more (--max-bodies)")
    if d["fragments"]:
        f = d["fragments"]
        s.append(f"stray fragments {len(f)} (isolated triangles not edge-connected to a body: mesh defect, often internal/duplicate faces), e.g. at "
                 + "  ".join(v3(x["min"]) for x in f[:3]))
    return s


def cmd_bodies(a):
    m = load(a.file, a.tol, not a.no_cache)
    groups, frags = face_groups(m)
    out = []
    for i, g in enumerate(groups[: a.max_bodies]):
        b = m.submesh([g], append=True)
        d = {"index": i, "faces": len(g), "watertight": b.is_watertight, "volume": b.volume, "area": b.area,
             **box(*b.bounds)}
        if b.is_watertight:
            d["genus"] = (2 - b.euler_number) // 2
        d["wall"] = wall_thickness(b, a.rays, a.max_wall)
        if not a.no_voxel:
            d["thin_link"] = thin_links(b, a.erode, a.pitch, a.voxels)
        out.append(r(d))
    return {"file": str(a.file), "body_count": len(groups), "fragments": len(frags), "min_wall_limit": a.min_wall, "bodies": out}


def txt_bodies(d):
    s = [f"{d['file']}: {d['body_count']} bodies" + (f" (+{d['fragments']} stray fragments, see info)" if d["fragments"] else "")]
    for b in d["bodies"]:
        s.append(f"#{b['index']}  vol {b['volume']:.1f} mm³  area {b['area']:.1f}  {b['faces']} tris  "
                 f"{'watertight' if b['watertight'] else 'OPEN'}" + (f"  genus {b['genus']}" if "genus" in b else ""))
        s.append(f"    bbox {v3(b['min'])} .. {v3(b['max'])}  size {ext(b['size'])}")
        w = b["wall"]
        if w["min"] is None:
            s.append("    wall: no ray hits (open surface?)")
        else:
            warn = f"  ** BELOW {d['min_wall_limit']:.1f} mm **" if w["min"] < d["min_wall_limit"] else ""
            s.append(f"    wall (ray, {w['rays']} samples): min {w['min']:.3f}  p1 {w['p1']:.3f}  p5 {w['p5']:.3f}  "
                     f"median {w['median']:.3f}{warn}")
            for t in w["thinnest"]:
                s.append(f"      {t['t']:.3f} mm at {v3(t['at'])} along {v3(-np.asarray(t['normal']))}")
            s.append(f"      (ignored: {w['edge_hits']} edge/sliver hits, {w['escaped_rays']} rays with no hit, "
                     f"{w['zero_hits']} zero-length hits = coincident faces; rays look {w['max_wall']} mm deep)")
        t = b.get("thin_link")
        if t:
            msg = (f"    thin-link: voxel pitch {t['pitch']:.3f}: components {t['components_before']}; after "
                   f"{t['erode']} mm erosion {t['components_after']} ({t['major_pieces']} major >= 1% vol), "
                   f"vanished {t['vanished']}, max inscribed r {t['max_inscribed_radius']:.2f}")
            s.append(msg + ("  ** THIN LINK: splits into major pieces **" if t["major_pieces"] > 1 else ""))
            if t["components_before"] > 1:
                s.append("      (>1 component before erosion: parts are joined only by features thinner than the pitch)")
            if t["components_after"] > t["major_pieces"]:
                s.append(f"      ({t['components_after'] - t['major_pieces']} minor pieces = thin fins/tips that detach)")
            if t["effective_erode"] > t["erode"]:
                s.append(f"      (pitch coarser than 2x erode: effective erosion ~{t['effective_erode']:.2f} mm; use --voxels/--pitch)")
            if t["components_after"] > 1:
                for pc in t["pieces"][: max(t["major_pieces"] + 2, 3)]:
                    s.append(f"      piece {pc['volume']:9.1f} mm³  {v3(pc['min'])} .. {v3(pc['max'])}")
            if t["open_columns"]:
                s.append(f"      ({t['open_columns']} voxel columns dropped: open mesh)")
    return s


def cmd_section(a):
    m = load(a.file, a.tol, not a.no_cache)
    axis = next(i for i, v in enumerate((a.x, a.y, a.z)) if v is not None)
    val = (a.x, a.y, a.z)[axis]
    n = np.eye(3)[axis]
    T = {0: [[0, 1, 0, 0], [0, 0, 1, 0], [1, 0, 0, -val]],  # (y, z)
         1: [[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, val]],  # (x, z)
         2: [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, -val]]}[axis]  # (x, y)
    uv = {0: "yz", 1: "xz", 2: "xy"}[axis]
    sec = m.section(plane_normal=n, plane_origin=n * val)
    res = {"file": str(a.file), "axis": AX[axis], "at": val, "uv": uv, "islands": [], "area": 0.0}
    if sec is None:
        return res
    p2, _ = sec.to_2D(to_2D=np.r_[T, [[0, 0, 0, 1]]])
    res["open_segments"] = len(p2.dangling)
    from shapely.ops import unary_union  # union: overlapping STEP solids give overlapping loops
    eps = 0.005  # morphological close: seal tessellation gaps between touching solids
    u = unary_union([q.buffer(eps, join_style=2) for q in p2.polygons_full]).buffer(-eps, join_style=2)
    polys = sorted(getattr(u, "geoms", [u]) if not u.is_empty else [], key=lambda q: -q.area)
    for poly in polys:
        isl = ring(poly)
        holes = [type(poly)(h) for h in poly.interiors]
        isl["holes"] = [ring(h) for h in holes if h.area >= 0.01]
        isl["sliver_holes"] = sum(h.area < 0.01 for h in holes)
        res["islands"].append(isl)
    res["area"] = sum(i["area"] for i in res["islands"])
    res = r(res)
    if a.png:
        plot_section(polys, res, a.png)
        res["png"] = str(a.png)
    return res


def txt_section(d):
    u, v = d["uv"]
    s = [f"{d['file']}  section {d['axis']}={d['at']}: {len(d['islands'])} islands, area {d['area']:.2f} mm²"]
    if d.get("open_segments"):
        s.append(f"  ({d['open_segments']} open segments not in any closed loop: open mesh?)")
    for i, isl in enumerate(d["islands"]):
        b = isl["bbox"]
        c = f"  Ø{isl['circle']['d']:.3f} round" if "circle" in isl else ""
        s.append(f"  #{i} {u}[{b[0]:.2f}, {b[2]:.2f}] {v}[{b[1]:.2f}, {b[3]:.2f}]  {isl['w']:.2f} x {isl['h']:.2f}  "
                 f"area {isl['area']:.2f}{c}  holes {len(isl['holes'])}")
        for h in isl["holes"]:
            if "circle" in h:
                s.append(f"      hole Ø{h['circle']['d']:.3f} at ({h['circle']['center'][0]:.2f}, {h['circle']['center'][1]:.2f})")
            else:
                s.append(f"      hole {h['w']:.2f} x {h['h']:.2f} at ({h['centroid'][0]:.2f}, {h['centroid'][1]:.2f}) area {h['area']:.2f}")
    return s


def plot_section(polys, d, png):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(10, 10))
    for poly, isl in zip(polys, d["islands"]):
        ax.fill(*poly.exterior.xy, color="#4a90d9", alpha=0.6, lw=0.8, ec="k")
        for h, hd in zip(poly.interiors, isl["holes"]):
            ax.fill(*h.xy, color="white", lw=0.8, ec="k")
            if "circle" in hd:
                ax.annotate(f"Ø{hd['circle']['d']:.2f}", hd["centroid"], ha="center", va="center", fontsize=7, color="crimson")
            else:  # top-left inside the hole, so nested islands don't cover it
                bb = hd["bbox"]
                ax.annotate(f"{hd['w']:.2f}x{hd['h']:.2f}", (bb[0], bb[3]), ha="left", va="top", fontsize=7, color="crimson")
        b = isl["bbox"]
        ax.annotate(f"{isl['w']:.2f} x {isl['h']:.2f}", (b[0], b[3]), fontsize=8, va="bottom")
    ax.set_aspect("equal")
    ax.grid(alpha=0.3)
    ax.set_xlabel(d["uv"][0])
    ax.set_ylabel(d["uv"][1])
    ax.set_title(f"{Path(d['file']).name}  {d['axis']}={d['at']}  area {d['area']:.1f} mm²")
    fig.savefig(png, dpi=110, bbox_inches="tight")


def cmd_probe(a):
    m = load(a.file, a.tol, not a.no_cache)
    ax = AX.index(a.axis)
    others = [i for i in range(3) if i != ax]
    c = [float(x) for x in a.at.split(",")]
    o = np.zeros(3)
    o[others], o[ax] = c, m.bounds[0][ax] - 1
    dvec = np.eye(3)[ax]
    loc, _, it = m.ray.intersects_location([o], [dvec], multiple_hits=True)
    flip = 1 if m.volume >= 0 else -1
    loc = np.asarray(loc).reshape(-1, 3)
    hits = sorted(zip(loc[:, ax], -np.sign(m.face_normals[np.asarray(it, int)] @ dvec) * flip))
    dedup = []
    for t, s in hits:  # a ray through a shared edge/vertex reports each triangle: count once
        if not (dedup and abs(dedup[-1][0] - t) < 1e-6 and dedup[-1][1] == s):
            dedup.append((t, s))
    runs, w = [], 0
    for (t0, s), (t1, _) in itertools.pairwise(dedup):
        w += s
        if t1 - t0 > 1e-9:
            kind = "solid" if w > 0 else "empty"
            if runs and runs[-1]["kind"] == kind:
                runs[-1]["end"], runs[-1]["len"] = t1, t1 - runs[-1]["start"]
            else:
                runs.append({"kind": kind, "start": t0, "end": t1, "len": t1 - t0})
    bal = sum(s for _, s in dedup)
    return r({"file": str(a.file), "axis": a.axis, "line": {AX[i]: v for i, v in zip(others, c)},
              "hits": len(dedup), "unbalanced": bal != 0, "runs": runs})


def txt_probe(d):
    line = ", ".join(f"{k}={v}" for k, v in d["line"].items())
    s = [f"{d['file']}  along {d['axis']} at {line}: {d['hits']} surface crossings"]
    if not d["runs"]:
        s.append("  line misses the solid")
    for q in d["runs"]:
        s.append(f"  {q['kind']:5}  {d['axis']} {q['start']:9.3f} -> {q['end']:9.3f}   len {q['len']:.3f}")
    if d["unbalanced"]:
        s.append("  (unbalanced crossings: open mesh or ray grazed an edge; try a nudged coordinate)")
    return s


def surface_pts(m, n):
    return np.r_[m.vertices, trimesh.sample.sample_surface(m, n, seed=1)[0]]


def closest(src_mesh, pts_other, tree, k=300):
    """Approx nearest via KD on samples, refined exactly with closest_point for the k best."""
    d, _ = tree.query(pts_other)
    cand = pts_other[np.argsort(d)[:k]]
    cp, dist, tri = trimesh.proximity.closest_point(src_mesh, cand)
    inside = np.einsum("ij,ij->i", cand - cp, src_mesh.face_normals[tri]) * np.sign(src_mesh.volume) < 0
    sd = np.where(inside & (dist > 1e-4), -dist, dist)
    i = np.argmin(sd)
    return sd[i], cand[i], cp[i]


def cmd_gap(a):
    A, B = (load(f, a.tol, not a.no_cache) for f in (a.a, a.b))
    lo, hi = np.maximum(A.bounds[0], B.bounds[0]), np.minimum(A.bounds[1], B.bounds[1])
    res = {"a": str(a.a), "b": str(a.b), "watertight": [A.is_watertight, B.is_watertight],
           "bbox_overlap": bool((lo < hi).all())}
    if res["bbox_overlap"]:
        g0, shape, p = grid_for(lo, hi, a.pitch, a.voxels)
        va, _ = voxelize(A, g0, shape, p)
        vb, _ = voxelize(B, g0, shape, p)
        ov = va & vb
        res["voxel_pitch"], res["overlap_volume"] = p, ov.sum() * p**3
        if ov.any():
            res["overlap_box"] = box(*vox_box(ov, g0, p))
            res["overlap_thickness"] = 2 * ndimage.distance_transform_edt(ov, sampling=p).max()
    pa, pb = surface_pts(A, a.samples), surface_pts(B, a.samples)
    d1, at_b, on_a = closest(A, pb, cKDTree(pa))
    d2, at_a, on_b = closest(B, pa, cKDTree(pb))
    res["min_distance"] = min(d1, d2)
    res["at_a"], res["at_b"] = (on_a, at_b) if d1 <= d2 else (at_a, on_b)
    res["intersecting"] = bool(res.get("overlap_volume", 0) > 0 or res["min_distance"] < -1e-3)
    return r(res)


def txt_gap(d):
    s = [f"A {d['a']}\nB {d['b']}"]
    if not all(d["watertight"]):
        s.append(f"  (watertight A={d['watertight'][0]} B={d['watertight'][1]}: open meshes make inside tests approximate)")
    if d["intersecting"]:
        s.append(f"INTERSECTING: overlap ≈ {d.get('overlap_volume', 0):.2f} mm³ (voxel pitch {d.get('voxel_pitch', 0):.3f})")
        if "overlap_box" in d:
            ob = d["overlap_box"]
            s.append(f"  overlap bbox {v3(ob['min'])} .. {v3(ob['max'])}  size {ext(ob['size'])}  "
                     f"max thickness ≈ {d['overlap_thickness']:.2f}")
    else:
        tag = "TOUCHING" if d["min_distance"] < 1e-3 else "clear"
        s.append(f"{tag}: min clearance {d['min_distance']:.3f} mm between A {v3(d['at_a'])} and B {v3(d['at_b'])}")
        if d["bbox_overlap"]:
            s.append(f"  voxel overlap 0 (pitch {d['voxel_pitch']:.3f})")
    return s


def cmd_tree(a):
    from build123d import GeomType, import_step
    shape = import_step(str(a.file))

    def node(s, depth):
        bb = s.bounding_box()
        d = {"type": type(s).__name__, "label": s.label or "", "solids": len(s.solids()),
             "volume": s.volume, **box([bb.min.X, bb.min.Y, bb.min.Z], [bb.max.X, bb.max.Y, bb.max.Z])}
        kids = list(getattr(s, "children", []) or [])
        if kids and depth < a.depth:
            d["children"] = [node(k, depth + 1) for k in kids]
        elif kids:
            d["children_hidden"] = len(kids)
        return d

    groups = {}
    for f in shape.faces():
        if f.geom_type != GeomType.CYLINDER:
            continue
        ax_ = f.axis_of_rotation
        dvec = np.array(tuple(ax_.direction))
        dvec = dvec * (1 if dvec[np.argmax(np.abs(dvec))] > 0 else -1)
        pos = np.array(tuple(ax_.position))
        pos = pos - (pos @ dvec) * dvec  # axis line point closest to origin
        vs = np.array([tuple(v) for v in f.vertices()]) @ dvec
        length = np.ptp(vs) if len(vs) > 1 else 0.0
        try:
            hole = bool(f.is_circular_concave)
        except (AttributeError, ValueError, RuntimeError):
            hole = None
        key = (round(f.radius, 3), hole, *np.round(dvec, 3), *np.round(pos, 2))
        g = groups.setdefault(key, {"d": 2 * f.radius, "hole": hole, "axis": dvec, "at": pos, "angle": 0.0, "length": 0.0})
        g["angle"] += np.degrees(f.area / (f.radius * length)) if length > 1e-6 else 0
        g["length"] = max(g["length"], length)
    cyl = sorted(groups.values(), key=lambda g: (not g["hole"], g["d"]))
    for g in cyl:
        g["full"] = g["angle"] > 350
    return r({"file": str(a.file), "root": node(shape, 0), "cylinders": cyl})


def txt_tree(d):
    s = [d["file"]]

    def walk(n, ind):
        s.append(f"{'  ' * ind}{n['type']} '{n['label']}'  solids {n['solids']}  vol {n['volume']:.1f}  "
                 f"{ext(n['size'])}  {v3(n['min'])} .. {v3(n['max'])}")
        for c in n.get("children", []):
            walk(c, ind + 1)
        if n.get("children_hidden"):
            s.append(f"{'  ' * (ind + 1)}... {n['children_hidden']} children (--depth)")
    walk(d["root"], 1)
    summ = {}
    for g in d["cylinders"]:
        kind = ("hole" if g["hole"] else "boss" if g["hole"] is False else "cyl") + ("" if g["full"] else " arc")
        summ.setdefault((kind, g["d"]), []).append(g)
    s.append(f"cylindrical surfaces: {len(d['cylinders'])} distinct axes ('arc' = partial, e.g. fillet/slot end)")
    for (kind, dia), gs in sorted(summ.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        locs = "  ".join(f"{v3(g['at'])}" for g in gs[:4]) + (" ..." if len(gs) > 4 else "")
        s.append(f"  {kind:9} Ø{dia:7.3f}  x{len(gs):<3} len {max(g['length'] for g in gs):6.2f}  "
                 f"axis {v3(gs[0]['axis'])}  at {locs}")
    return s


# ---------------------------------------------------------------- cli
def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="machine-readable output")
    common.add_argument("--tol", type=float, default=0.01, help="STEP tessellation tolerance mm")
    common.add_argument("--no-cache", action="store_true", help="re-tessellate STEP")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("info", parents=[common], help="bbox, volume, watertight, bodies")
    p.add_argument("file", type=Path)
    p.add_argument("--max-bodies", type=int, default=20)
    p = sub.add_parser("bodies", parents=[common], help="per-body detail, min wall, thin links")
    p.add_argument("file", type=Path)
    p.add_argument("--max-bodies", type=int, default=10)
    p.add_argument("--erode", type=float, default=0.2, help="erosion depth mm for thin-link check")
    p.add_argument("--pitch", type=float, default=0.1, help="finest voxel pitch mm")
    p.add_argument("--voxels", type=float, default=2e7, help="voxel budget per body")
    p.add_argument("--rays", type=int, default=20000, help="surface samples for wall thickness")
    p.add_argument("--min-wall", type=float, default=0.8, help="warn below this wall thickness")
    p.add_argument("--max-wall", type=float, default=20.0, help="ray length; thicker walls count as escaped")
    p.add_argument("--no-voxel", action="store_true", help="skip the thin-link voxel check")
    p = sub.add_parser("section", parents=[common], help="cross-section islands and holes")
    p.add_argument("file", type=Path)
    g = p.add_mutually_exclusive_group(required=True)
    for c in AX:
        g.add_argument(f"--{c}", type=float)
    p.add_argument("--png", type=Path)
    p = sub.add_parser("probe", parents=[common], help="solid/empty runs along an axis-aligned line")
    p.add_argument("file", type=Path)
    p.add_argument("--axis", choices=list(AX), required=True)
    p.add_argument("--at", required=True, help="the other two coords in xyz order, e.g. --axis y --at X,Z")
    p = sub.add_parser("gap", parents=[common], help="intersection volume or min clearance between two parts")
    p.add_argument("a", type=Path)
    p.add_argument("b", type=Path)
    p.add_argument("--pitch", type=float, default=0.05)
    p.add_argument("--voxels", type=float, default=3e7)
    p.add_argument("--samples", type=int, default=100000)
    p = sub.add_parser("tree", parents=[common], help="STEP children/labels and cylinder diameters")
    p.add_argument("file", type=Path)
    p.add_argument("--depth", type=int, default=2)
    argv = list(sys.argv[1:] if argv is None else argv)
    for i in range(len(argv) - 1):  # allow "--at -12.5,3" (argparse treats it as an option)
        if argv[i] in ("--at", "--x", "--y", "--z") and argv[i + 1][:1] == "-":
            argv[i], argv[i + 1] = f"{argv[i]}={argv[i + 1]}", ""
    a = ap.parse_args([x for x in argv if x != ""])
    if a.cmd == "tree" and a.file.suffix.lower() not in STEP_EXT:
        ap.error("tree needs a .step/.stp file")
    t = time.time()
    cmd, txt = {"info": (cmd_info, txt_info), "bodies": (cmd_bodies, txt_bodies), "section": (cmd_section, txt_section),
                "probe": (cmd_probe, txt_probe), "gap": (cmd_gap, txt_gap), "tree": (cmd_tree, txt_tree)}[a.cmd]
    res = cmd(a)
    if a.json:
        json.dump(r(res), sys.stdout, separators=(",", ":"))
        print()
    else:
        print("\n".join(txt(res)), flush=True)
        print(f"[{time.time() - t:.2f}s]", file=sys.stderr)


if __name__ == "__main__":
    main()
