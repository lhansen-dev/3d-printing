"""Render meshes / CAD into PNG views and print sanity stats, so Claude can visually check a design.

    uv run tools/render.py models/foo/out/foo.stl            # -> foo_views.png next to the STL
    uv run tools/render.py a.stl b.step                      # one PNG per file (a_views.png, b_views.png)
    uv run tools/render.py plate.stl case.stl --scene        # all files in one PNG, one colour each -> plate_scene.png
    uv run tools/render.py card.stl --detail top             # one big high-res ortho view -> card_top.png
    uv run tools/render.py card.stl --detail top --res 4000  # even sharper (pixels on the long side)

Inputs: STL / OBJ / PLY / 3MF (trimesh) and STEP / STP (build123d import, then tessellated).
Views: iso (from front-right-top), front (from -Y), right (from +X), top (from +Z), bottom (from -Z, looking
up, X still to the right) + a stats panel. All views are orthographic, z-buffered in numpy and drawn with
imshow, with outlines (silhouettes, creases, height steps), so raised or sunk text and logos show up even
when they face the camera flat. Cost scales with pixels, not triangles, so no decimation is needed.
Axis ticks are in mm, in the part's own coordinates (reversed axes are labelled).

Stats (stdout, and in the image): extents, volume, watertight, open / non-manifold edges, body count,
bed contact and >45 deg overhang area, X2D bed fit, and a thin-link check: the part is voxelized
(0.15 mm pitch, coarser for big parts, the pitch is printed), eroded by one voxel, and if a body falls
apart the link is reported with its approximate location ("thin link(s) < ~2 x pitch").

Options:
  --scene          render all inputs together (legend + per-file stats)
  --detail VIEW    only one large view: top, bottom, front, back, left, right, iso
  --res PX         raster resolution (long side) of each ortho view; default 700 (grid) / 2400 (detail)
  --out PATH       output PNG (single file or --scene only)
  --pitch MM       thin-link voxel pitch (default auto: 0.15 mm, coarser so the grid stays <= ~40 M voxels)
  --no-thin        skip the thin-link check (faster)
"""

import argparse
import sys
import tempfile
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker
import numpy as np
import trimesh
from matplotlib.patches import Patch

BED = np.array([256.0, 256.0, 256.0])  # X2D build volume
RIGHT_NOZZLE_MIN_X = 20.5  # right nozzle can't reach x < 20.5 mm
MAX_VOXELS = 40_000_000  # thin-link grid budget
PITCH_STEPS = (0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0)
COLORS = [(0.15, 0.55, 0.9), (0.95, 0.55, 0.1), (0.2, 0.7, 0.3), (0.85, 0.25, 0.3),
          (0.55, 0.4, 0.8), (0.6, 0.45, 0.3), (0.9, 0.45, 0.75), (0.5, 0.5, 0.5)]

# name: (screen-right u, screen-up v, toward-viewer w)
VIEWS = {
    "front": ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
    "back": ((-1, 0, 0), (0, 0, 1), (0, 1, 0)),
    "right": ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
    "left": ((0, -1, 0), (0, 0, 1), (-1, 0, 0)),
    "top": ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    "bottom": ((1, 0, 0), (0, -1, 0), (0, 0, -1)),
}


def _iso(elev=30.0, azim=-60.0):
    """View from the front-right-top (same convention as matplotlib's elev / azim)."""
    e, a = np.radians(elev), np.radians(azim)
    w = np.array([np.cos(e) * np.cos(a), np.cos(e) * np.sin(a), np.sin(e)])
    u = np.cross((0, 0, 1), w)
    u /= np.linalg.norm(u)
    return tuple(u), tuple(np.cross(w, u)), tuple(w)


VIEWS["iso"] = _iso()
TITLES = {"front": "front (from -Y)", "right": "right (from +X)", "top": "top (from +Z)",
          "bottom": "bottom (from -Z, looking up)", "back": "back (from +Y)", "left": "left (from -X)",
          "iso": "iso (from front-right-top)"}
AXIS_NAMES = "XYZ"


# ----------------------------------------------------------------------------------------------- loading
def load(path: Path) -> tuple[trimesh.Trimesh, dict]:
    """Load a mesh file or a STEP file (tessellated) as one Trimesh. info carries format-specific extras."""
    info = {}
    if path.suffix.lower() in (".step", ".stp"):
        from build123d import export_stl, import_step

        shape = import_step(str(path))
        info["solids"] = len(shape.solids())
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / "t.stl"
            export_stl(shape, str(tmp), tolerance=0.01, angular_tolerance=0.1)
            mesh = trimesh.load(tmp, force="mesh")
    elif path.suffix.lower() == ".3mf":
        # Bambu/MakerWorld 3MFs reference meshes from 3D/Objects/*.model, which trimesh's loader
        # gets wrong (every object of the file in every component); read the parts ourselves
        from meshops import read_3mf_parts

        parts = read_3mf_parts(path, apply_build=True)
        info["parts"] = [p["name"] for p in parts]
        mesh = trimesh.util.concatenate([p["mesh"] for p in parts])
    else:
        mesh = trimesh.load(path, force="mesh")
    return mesh, info


# ------------------------------------------------------------------------------------- ray / grid hits
def _hits(P, D, a0, b0, p, na, nb, chunk=3_000_000):
    """For triangles projected to 2D (P: n x 3 x 2) with depth D (n x 3), find every grid cell centre
    (a0 + (i + .5) p, b0 + (j + .5) p), i < na, j < nb, that lies inside a triangle.
    Yields (i, j, depth, triangle index) arrays in chunks to bound memory."""
    jit = p * np.array([1.37e-3, 0.71e-3])  # off-centre sample points: avoid exact hits on shared edges
    o = np.array([a0, b0]) + jit
    e1, e2 = P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]
    den = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
    lo = np.maximum(np.ceil((P.min(1) - o) / p - 0.5), 0).astype(np.int64)
    hi = np.minimum(np.floor((P.max(1) - o) / p - 0.5), [na - 1, nb - 1]).astype(np.int64)
    w = hi - lo + 1
    idx = np.nonzero((w > 0).all(1) & (np.abs(den) > 1e-12))[0]
    if not len(idx):
        return
    cnt = w[idx, 0] * w[idx, 1]
    cum = np.cumsum(cnt)
    inv = np.divide(1.0, den, out=np.zeros_like(den), where=den != 0)
    dd1, dd2 = D[:, 1] - D[:, 0], D[:, 2] - D[:, 0]
    s = 0
    while s < len(idx):
        base = cum[s - 1] if s else 0
        e = max(int(np.searchsorted(cum, base + chunk, side="right")), s + 1)
        c = cnt[s:e]
        t = np.repeat(idx[s:e], c)
        off = np.arange(len(t)) - np.repeat(np.cumsum(c) - c, c)
        wa = w[t, 0]
        ia = lo[t, 0] + off % wa
        ib = lo[t, 1] + off // wa
        qa = o[0] + (ia + 0.5) * p - P[t, 0, 0]
        qb = o[1] + (ib + 0.5) * p - P[t, 0, 1]
        l1 = (qa * e2[t, 1] - qb * e2[t, 0]) * inv[t]
        l2 = (e1[t, 0] * qb - e1[t, 1] * qa) * inv[t]
        k = (l1 >= 0) & (l2 >= 0) & (l1 + l2 <= 1)
        t, l1, l2 = t[k], l1[k], l2[k]
        yield ia[k], ib[k], D[t, 0] + l1 * dd1[t] + l2 * dd2[t], t
        s = e


# ------------------------------------------------------------------------------------------ voxels
def auto_pitch(mesh) -> float:
    ext = mesh.extents + 0.3
    want = (np.prod(ext) / MAX_VOXELS) ** (1 / 3)
    return next((p for p in PITCH_STEPS if p >= want), float(np.ceil(want)))


def voxelize(mesh, pitch):
    """Solid voxelization by vertical rays (winding number, or parity if the winding is inconsistent).
    Returns (bool grid [x, y, z], origin corner)."""
    lo, hi = mesh.bounds
    org = lo - pitch
    n = np.ceil((hi - lo) / pitch).astype(int) + 2
    tris = mesh.triangles
    if mesh.is_winding_consistent:
        sgn = -np.sign(mesh.face_normals[:, 2]) * (1 if mesh.volume >= 0 else -1)
    else:
        sgn = None
    delta = np.zeros((n[0], n[1], n[2] + 1), np.int8)
    for ia, ib, d, t in _hits(tris[:, :, :2], tris[:, :, 2], org[0], org[1], pitch, n[0], n[1]):
        k = np.clip(np.ceil((d - org[2]) / pitch - 0.5), 0, n[2]).astype(np.intp)
        np.add.at(delta, (ia, ib, k), 1 if sgn is None else sgn[t].astype(np.int8))
    acc = np.cumsum(delta[:, :, :-1], axis=2, dtype=np.int16)
    return (acc % 2 == 1 if sgn is None else acc > 0), org


def thin_link_check(mesh, pitch=None):
    """Voxelize, erode one voxel and look for bodies that fall apart. Returns a dict of results."""
    from scipy import ndimage

    t0 = time.perf_counter()
    pitch = pitch or auto_pitch(mesh)
    vox, org = voxelize(mesh, pitch)
    lab0, n0 = ndimage.label(vox)
    sizes0 = np.bincount(lab0.ravel(), minlength=n0 + 1)
    er = ndimage.binary_erosion(vox)
    lab1, n1 = ndimage.label(er)
    sizes1 = np.bincount(lab1.ravel(), minlength=n1 + 1)
    min_vox = 8  # ignore crumbs of the erosion
    sig = np.nonzero(sizes1 >= min_vox)[0]
    sig = sig[sig > 0]
    # which original component each significant eroded piece belongs to
    first = ndimage.maximum(lab0, lab1, sig) if len(sig) else []  # all voxels of a piece share one parent
    parent = dict(zip(sig.tolist(), np.asarray(first, dtype=np.int64).tolist()))
    pieces = {}
    for piece, comp in parent.items():
        pieces.setdefault(comp, []).append(piece)
    links = []
    slices0 = ndimage.find_objects(lab0)
    for comp, ps in pieces.items():
        if len(ps) < 2:
            continue
        sl = tuple(slice(max(s.start - 1, 0), s.stop + 1) for s in slices0[comp - 1])
        links += _locate_links(lab0[sl] == comp, lab1[sl], ps, org + pitch * np.array([s.start for s in sl]), pitch)
    gaps = _near_gaps(lab0, n0, sizes0, org, pitch) if n0 > 1 else []
    return dict(pitch=pitch, vox_bodies=int((sizes0[1:] >= min_vox).sum()), links=links, gaps=gaps,
                vox_volume=float(vox.sum()) * pitch ** 3, grid=tuple(vox.shape), secs=time.perf_counter() - t0)


def _locate_links(mask, lab1, pieces, org, pitch, maxit=400):
    """Grow the eroded pieces back inside the original body (geodesically); where two pieces meet is
    the thin link. Returns [(centre xyz, (piece a, piece b), size in voxels)]."""
    L = np.where(np.isin(lab1, pieces), lab1, 0).astype(np.int32)
    L[~mask] = 0
    todo = np.argwhere(mask & (L == 0))
    nb6 = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]])
    shp = np.array(L.shape)
    for _ in range(maxit):
        if not len(todo):
            break
        best = np.zeros(len(todo), np.int32)
        for d in nb6:
            q = np.clip(todo + d, 0, shp - 1)
            v = L[q[:, 0], q[:, 1], q[:, 2]]
            best = np.where(best == 0, v, best)
        got = best > 0
        if not got.any():
            break
        L[tuple(todo[got].T)] = best[got]
        todo = todo[~got]
    out = {}
    for ax in range(3):
        a = [slice(None)] * 3
        b = [slice(None)] * 3
        a[ax], b[ax] = slice(None, -1), slice(1, None)
        la, lb = L[tuple(a)], L[tuple(b)]
        hit = (la > 0) & (lb > 0) & (la != lb)
        for i, j, k in np.argwhere(hit):
            key = tuple(sorted((int(la[i, j, k]), int(lb[i, j, k]))))
            out.setdefault(key, []).append((i, j, k))
    res = []
    for key, pts in out.items():
        c = org + (np.mean(pts, axis=0) + 0.5) * pitch
        res.append((c, key, len(pts)))
    return sorted(res, key=lambda r: r[2])


def _near_gaps(lab0, n0, sizes0, org, pitch, max_bodies=30):
    """Separate voxel bodies that come within ~3 voxels of each other (near-touching parts, or a link
    thinner than the pitch). Returns [(centre xyz, (body a, body b))]."""
    from scipy import ndimage

    big = [i for i in range(1, n0 + 1) if sizes0[i] >= 8]
    if len(big) < 2 or len(big) > max_bodies:
        return []
    slices = ndimage.find_objects(lab0)
    res = []
    ball = ndimage.generate_binary_structure(3, 3)
    for i in big:
        sl = tuple(slice(max(s.start - 3, 0), s.stop + 3) for s in slices[i - 1])
        sub = lab0[sl]
        grown = ndimage.binary_dilation(sub == i, ball, iterations=3)  # reaches across <= 2 empty voxels
        other = grown & (sub > i) & np.isin(sub, big)
        for j in np.unique(sub[other]):
            pts = np.argwhere(other & (sub == j))
            res.append((org + (pts.mean(0) + np.array([s.start for s in sl]) + 0.5) * pitch, (i, int(j))))
    return res


# ------------------------------------------------------------------------------------------- stats
def mesh_stats(mesh, info=None, thin=True, pitch=None) -> dict:
    lo, hi = mesh.bounds
    ext = hi - lo
    es = mesh.edges_sorted.astype(np.int64)
    _, counts = np.unique(es[:, 0] * (len(mesh.vertices) + 1) + es[:, 1], return_counts=True)
    fn, fa = mesh.face_normals, mesh.area_faces
    z = mesh.triangles[:, :, 2]
    on_bed = (z.max(1) < lo[2] + 0.01) & (fn[:, 2] < -0.99)
    over = (fn[:, 2] < -np.cos(np.radians(45))) & ~on_bed
    st = dict(lo=lo, hi=hi, ext=ext, volume=mesh.volume, watertight=mesh.is_watertight,
              open_edges=int((counts == 1).sum()), nonmanifold=int((counts > 2).sum()),
              bodies=mesh.body_count, tris=len(mesh.faces), bed_area=fa[on_bed].sum(),
              overhang_area=fa[over].sum(), **(info or {}))
    if thin:
        st["thin"] = thin_link_check(mesh, pitch)
    return st


def stat_lines(name, st) -> list[str]:
    lo, hi, ext = st["lo"], st["hi"], st["ext"]
    L = [name,
         f"  extents  {ext[0]:.2f} x {ext[1]:.2f} x {ext[2]:.2f} mm",
         f"           min ({lo[0]:.1f}, {lo[1]:.1f}, {lo[2]:.1f})  max ({hi[0]:.1f}, {hi[1]:.1f}, {hi[2]:.1f})",
         f"  volume   {st['volume'] / 1000:.2f} cm3  (~{st['volume'] / 1000 * 1.24:.1f} g PLA if solid)",
         f"  mesh     {st['tris']:,} tris, watertight {'yes' if st['watertight'] else 'NO'}",
         f"           open edges {st['open_edges']}, non-manifold edges {st['nonmanifold']}",
         f"  bodies   {st['bodies']}" + (f"  (STEP solids: {st['solids']})" if "solids" in st else ""),
         f"  bed      contact {st['bed_area']:.0f} mm2 at z={lo[2]:.2f}",
         f"           overhang >45deg {st['overhang_area']:.0f} mm2 (as oriented)"]
    th = st.get("thin")
    if th:
        p = th["pitch"]
        g = th["grid"]
        head = f"  thin     voxel pitch {p:g} mm, grid {g[0]}x{g[1]}x{g[2]}, {th['secs']:.1f} s\n           "
        warn = []
        if th["vox_bodies"] > st["bodies"]:
            warn.append(f"    WARNING {th['vox_bodies']} voxel bodies > {st['bodies']} mesh bodies:\n"
                        f"      something is joined only by a link thinner than ~{p:g} mm")
        for c, _, n in th["links"]:
            warn.append(f"    WARNING thin link < ~{2 * p:.2g} mm near ({c[0]:.1f}, {c[1]:.1f}, {c[2]:.1f})"
                        f" [{n} vox contact]")
        for c, _ in th["gaps"]:
            warn.append(f"    WARNING two bodies within ~{3 * p:.2g} mm near ({c[0]:.1f}, {c[1]:.1f}, {c[2]:.1f})\n"
                        "      (near-touching, or joined by a sliver thinner than the pitch)")
        if len(warn) > 12:
            warn = warn[:10] + [f"    ... and {len(warn) - 10} more"]
        L.append(head + ("see warnings below" if warn else f"OK: no link < ~{2 * p:.2g} mm joins thicker parts"))
        if th["vox_bodies"] < st["bodies"]:
            L.append(f"           note: {st['bodies']} mesh shells touch/overlap into {th['vox_bodies']} solid(s)"
                     " (slicer unions them)")
        L += warn
    fits = bool((ext <= BED + 1e-6).all())
    L.append(f"  X2D      {'fits' if fits else 'DOES NOT FIT'} 256x256x256"
             + ("" if fits else f" (over by {', '.join(f'{a} {e - b:.1f}' for a, e, b in zip('XYZ', ext, BED) if e > b)})"))
    if fits and ext[0] > BED[0] - RIGHT_NOZZLE_MIN_X:
        L.append(f"           X extent > {BED[0] - RIGHT_NOZZLE_MIN_X:g} mm: part must reach into x < {RIGHT_NOZZLE_MIN_X}\n"
                 "           (right nozzle can't print support interfaces there)")
    elif fits:
        L.append(f"           room to keep clear of the right-nozzle no-go zone x < {RIGHT_NOZZLE_MIN_X}")
    return L


# ------------------------------------------------------------------------------------------ raster
class Scene:
    """All meshes concatenated, with a per-face object id and colour."""

    def __init__(self, meshes):
        self.V = np.vstack([m.vertices for m in meshes])
        offs = np.cumsum([0] + [len(m.vertices) for m in meshes])
        self.F = np.vstack([m.faces + o for m, o in zip(meshes, offs)])
        self.obj = np.concatenate([np.full(len(m.faces), i) for i, m in enumerate(meshes)])
        self.N = np.vstack([m.face_normals for m in meshes])
        # back-face culling only where the normals can be trusted
        self.oriented = np.concatenate([np.full(len(m.faces), m.is_winding_consistent and m.volume > 0)
                                        for m in meshes])
        self.lo, self.hi = self.V.min(0), self.V.max(0)


def raster(scene, view, res, colors):
    """Z-buffered orthographic render. Returns (rgb image, extent, (u, v, w))."""
    u, v, w = (np.array(a, float) for a in VIEWS[view])
    T = scene.V[scene.F]
    keep = ~scene.oriented | (scene.N @ w > -1e-9)
    fidx = np.nonzero(keep)[0]
    T = T[fidx]
    P = np.stack([T @ u, T @ v], axis=2)
    D = T @ w
    pu, pv = scene.V @ u, scene.V @ v
    (u0, u1), (v0, v1) = (pu.min(), pu.max()), (pv.min(), pv.max())
    pad = 0.03 * max(u1 - u0, v1 - v0, 1e-3)
    u0, u1, v0, v1 = u0 - pad, u1 + pad, v0 - pad, v1 + pad
    p = max(u1 - u0, v1 - v0) / res
    W, H = int(np.ceil((u1 - u0) / p)), int(np.ceil((v1 - v0) / p))
    zbuf = np.full(W * H, -np.inf)
    cands = []
    for ia, ib, d, t in _hits(P, D, u0, v0, p, W, H):
        pix = ib * W + ia
        np.maximum.at(zbuf, pix, d)
        k = d >= zbuf[pix]
        cands.append((pix[k], d[k], t[k]))
    fid = np.full(W * H, -1)
    if cands:
        pix, d, t = (np.concatenate(c) for c in zip(*cands))
        k = d == zbuf[pix]
        fid[pix[k]] = fidx[t[k]]
    fid = fid.reshape(H, W)
    cov = fid >= 0
    depth = np.where(cov, zbuf.reshape(H, W), 0.0)
    f = np.where(cov, fid, 0)
    N = scene.N[f]
    N *= np.where((N @ w) < 0, -1.0, 1.0)[..., None]  # face the viewer
    nu, nv, nw = N @ u, N @ v, N @ w
    # light from upper-left, slightly in front
    L = w + 0.55 * v - 0.35 * u
    L /= np.linalg.norm(L)
    lam = np.clip(N @ L, 0, 1)
    dmin, dmax = depth[cov].min() if cov.any() else 0, depth[cov].max() if cov.any() else 1
    dn = np.where(cov, (depth - dmin) / max(dmax - dmin, 1e-9), 0)
    shade = (0.32 + 0.68 * lam) * (0.72 + 0.28 * dn)
    base = np.asarray(colors, float)[scene.obj[f]]
    img = base * shade[..., None]

    # outlines: silhouettes, creases, object boundaries and height steps (vs. the local plane)
    edge = np.zeros((H, W), bool)
    thr = 0.04 + 0.75 * p
    obj = np.where(cov, scene.obj[f], -1)
    for ax, slope in ((1, -nu / np.maximum(nw, 1e-3)), (0, -nv / np.maximum(nw, 1e-3))):
        A = [slice(None)] * 2
        B = [slice(None)] * 2
        A[ax], B[ax] = slice(None, -1), slice(1, None)
        A, B = tuple(A), tuple(B)
        both = cov[A] & cov[B]
        dd = np.where(both, depth[B] - depth[A], 0)
        steep = (nw[A] < 0.2) | (nw[B] < 0.2)
        step = both & ~steep & (np.abs(dd - p * 0.5 * (slope[A] + slope[B])) > thr)
        crease = both & ((N[A] * N[B]).sum(-1) < 0.8)
        objb = both & (obj[A] != obj[B])
        sil = cov[A] != cov[B]
        ea = crease | objb | (sil & cov[A]) | (step & (dd < 0))
        eb = (sil & cov[B]) | (step & (dd > 0))
        edge[A] |= ea
        edge[B] |= eb
    img[edge] *= 0.2
    img[~cov] = 1.0
    return img, (u0, u0 + W * p, v0, v0 + H * p), (u, v, w)


def draw_ortho(ax, scene, view, res, colors, title=None):
    img, ext, (u, v, w) = raster(scene, view, res, colors)
    ax.imshow(img, origin="lower", extent=ext, interpolation="antialiased")
    ax.set_title(title or TITLES[view])
    if view == "iso":  # no meaningful mm ticks: draw an axis triad instead
        ax.set_xticks([]), ax.set_yticks([])
        tri = ax.inset_axes([0.0, 0.0, 0.14, 0.14])
        tri.set_xlim(-1.5, 1.5), tri.set_ylim(-1.5, 1.5), tri.axis("off")
        for k, (name, c) in enumerate(zip(AXIS_NAMES, ("tab:red", "tab:green", "tab:blue"))):
            d = np.array([u[k], v[k]])
            tri.annotate("", d, (0, 0), arrowprops=dict(arrowstyle="->", color=c, lw=1.5))
            tri.text(*(d * 1.35), name, color=c, ha="center", va="center", fontsize=9, weight="bold")
        return
    for vec, setl, axis in ((u, ax.set_xlabel, ax.xaxis), (v, ax.set_ylabel, ax.yaxis)):
        i = int(np.argmax(np.abs(vec)))
        sgn = np.sign(vec[i])
        setl(f"{AXIS_NAMES[i]} (mm)" + ("  [reversed]" if sgn < 0 else ""))
        if sgn < 0:  # tick labels in true coordinates
            axis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda x, _: f"{-x + 0:g}"))
    ax.set_aspect("equal")


# ------------------------------------------------------------------------------------------- figures
def figure_grid(scene, names, stats, colors, title, out, res):
    fig = plt.figure(figsize=(19, 12.5))
    for i, view in enumerate(("iso", "front", "right", "top", "bottom"), 1):
        draw_ortho(fig.add_subplot(2, 3, i), scene, view, res, colors)
    ax = fig.add_subplot(2, 3, 6)
    ax.axis("off")
    text = "\n".join(line for nm in names for line in stat_lines(nm, stats[nm]) + [""])
    ax.text(0, 1, text, va="top", ha="left", family="monospace", fontsize=8.5 if len(names) == 1 else 7,
            transform=ax.transAxes, wrap=True)
    if len(names) > 1:
        ax.legend(handles=[Patch(color=c, label=n) for n, c in zip(names, colors)], loc="lower left", fontsize=9)
    fig.suptitle(title, fontsize=12)
    fig.tight_layout(w_pad=3)
    fig.savefig(out, dpi=100)
    plt.close(fig)


def figure_detail(scene, names, colors, view, title, out, res):
    u, v, _ = (np.array(a) for a in VIEWS[view])
    aspect = np.ptp(scene.V @ v) / max(np.ptp(scene.V @ u), 1e-6)
    fw = 16.0
    fig = plt.figure(figsize=(fw, min(max(fw * aspect, 4), 24) + 1.0))
    draw_ortho(fig.add_subplot(), scene, view, res, colors)
    dpi = max(100, int(res / fw * 1.15))
    if len(names) > 1:
        fig.legend(handles=[Patch(color=c, label=n) for n, c in zip(names, colors)], loc="upper right")
    fig.suptitle(title, fontsize=12)
    fig.tight_layout()
    fig.savefig(out, dpi=dpi)
    plt.close(fig)


def render(path, scene_paths=None, out=None, detail=None, res=None, thin=True, pitch=None) -> Path:
    """Render one file (or several with scene_paths) and print stats. Returns the PNG path."""
    paths = [Path(p) for p in (scene_paths or [path])]
    meshes, stats, names = [], {}, []
    for p in paths:
        t0 = time.perf_counter()
        mesh, info = load(p)
        st = mesh_stats(mesh, info, thin=thin, pitch=pitch)
        names.append(p.name)
        stats[p.name] = st
        meshes.append(mesh)
        print("\n".join(stat_lines(p.name, st)), f"\n  (loaded + checked in {time.perf_counter() - t0:.1f} s)")
    colors = [COLORS[i % len(COLORS)] for i in range(len(paths))]
    scene = Scene(meshes)
    first = paths[0]
    if out is None:
        stem = first.stem + ("_scene" if len(paths) > 1 else "")
        out = first.with_name(f"{stem}_{detail}.png" if detail else f"{stem}{'' if len(paths) > 1 else '_views'}.png")
    out = Path(out)
    if len(paths) == 1:
        st = stats[names[0]]
        e = st["ext"]
        title = (f"{names[0]}  —  {e[0]:.1f} x {e[1]:.1f} x {e[2]:.1f} mm  —  watertight={st['watertight']}  "
                 f"vol={st['volume'] / 1000:.2f} cm³  bodies={st['bodies']}")
        th = st.get("thin")
        if th and (th["links"] or th["gaps"] or th["vox_bodies"] > st["bodies"]):
            title += "  —  THIN-LINK WARNING"
    else:
        title = "scene: " + ", ".join(names)
    t0 = time.perf_counter()
    if detail:
        figure_detail(scene, names, colors, detail, title, out, res or 2400)
    else:
        figure_grid(scene, names, stats, colors, title, out, res or 700)
    print(f"  (rendered in {time.perf_counter() - t0:.1f} s)")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--scene", action="store_true", help="render all files together in one PNG")
    ap.add_argument("--detail", choices=[*VIEWS, "iso"], help="one large high-res view")
    ap.add_argument("--res", type=int, help="raster px on the long side per ortho view")
    ap.add_argument("--out", type=Path, help="output PNG (single file or --scene)")
    ap.add_argument("--pitch", type=float, help="thin-link voxel pitch in mm (default auto)")
    ap.add_argument("--no-thin", action="store_true", help="skip the thin-link check")
    a = ap.parse_args(argv)
    if a.out and len(a.files) > 1 and not a.scene:
        ap.error("--out needs a single file or --scene")
    kw = dict(out=a.out, detail=a.detail, res=a.res, thin=not a.no_thin, pitch=a.pitch)
    if a.scene:
        print(render(a.files[0], scene_paths=a.files, **kw))
    else:
        for f in a.files:
            print(render(f, **kw))


if __name__ == "__main__":
    sys.exit(main())
