"""Dactyl wrist rests: two free-standing palm pads, one per hand, for the Dactyl keyboard in this project.

Angular, like the case: a single flat top plane (tented to match the keyboard, dropping slightly toward you),
chamfered top edges, straight sides with 45 degree cut corners. The back face follows the case's real footprint
(case at its base plus the bottom plate) at a GAP of 1 mm, notches and all, so each pad nests against the case
and around its thumb cluster. The case's front wall is vertical up to ~10 mm and leans back above that, so a
vertical back face fitted at the base is the tightest fit that still slides in.

Needs ../out/{case,plate}_{left,right}.stl (run that project's mods.py if missing).
Run:  uv run projects/dactyl_keeb/wrist_rest/model.py
Print (lightning infill 10%, 4 top / 2 bottom layers, 2 walls: 96 g for both vs 196 g at the default 15% grid;
5% saves 20 g more but risks dips in the big flat top; 1 wall leaves thin, weak sides; a hollow, bottomless shell would need support filling the
cavity under the top):
      uv run tools/make_project.py projects/dactyl_keeb/wrist_rest/out/dactyl_wrist_rest_left.stl \\
          projects/dactyl_keeb/wrist_rest/out/dactyl_wrist_rest_right.stl --out projects/dactyl_keeb/wrist_rest/out/dactyl_wrist_rest.3mf \\
          --set sparse_infill_pattern=lightning --set sparse_infill_density=10% \\
          --set top_shell_layers=4 --set bottom_shell_layers=2 --open
"""
import sys
from pathlib import Path

import numpy as np
import shapely
import trimesh
from build123d import Axis, Keep, Plane, Polygon as BPolygon, Vector, chamfer, extrude, split
from shapely.geometry import Polygon
from shapely.ops import unary_union

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "tools"))
from export import export  # noqa: E402

CASE = HERE.parent / "out"

# --- key dimensions (mm), keyboard frame: x right, y toward the back, z up. Numbers are for the left pad. ---
X_OUT = -167.0          # outer side flush with the case's outer wall (case x -166.97)
X_IN = -41.0            # inner side in line with the thumb cluster's front tip (case: x -41, y -56.9)
Y_FRONT = -120.0        # front edge
CORNER = 12.0           # 45 degree cut on the two front corners (plan view)
GAP = 1.0               # clearance to the case footprint
H_OUT, H_IN = 28.0, 44.0  # top plane height at the outer and inner side (back edge): ~7 deg tent, case ~10 deg.
                          # Bottom-row keycap tops are ~41 mm (outer) to ~61 mm (inner), measured from the CAD.
FRONT_DROP = 4.0        # the top plane is this much lower at the front edge than at the back
TOP_CHAMFER = 5.0       # 45 degree chamfer round the top face
BOTTOM_CHAMFER = 0.6    # elephant foot
MERGE_DEG = 8.0         # outline joints straighter than this are merged, if the gap stays >= MIN_GAP
MIN_GAP = 0.6
SLICE_Z = 3.5           # case footprint height (the plate is z 0-5, the case starts at z 3)


def footprint():
    """Keyboard footprint at its base (case + bottom plate), straight segments only."""
    polys = []
    for f, z in (("case_left.stl", SLICE_Z), ("case_right.stl", SLICE_Z), ("plate_left.stl", 2.5), ("plate_right.stl", 2.5)):
        m = trimesh.load(CASE / f)
        planar, T = m.section(plane_origin=(0, 0, z), plane_normal=(0, 0, 1)).to_2D()
        for p in planar.polygons_full:
            c = np.asarray(p.exterior.coords)
            polys.append(Polygon(trimesh.transform_points(np.column_stack([c, np.zeros(len(c))]), T)[:, :2]))
    return shapely.simplify(unary_union(polys), 0.3)


def plan(foot, s):
    """Plan outline for one side (s = -1 left, +1 right): a box with cut front corners, minus the footprint + GAP."""
    xo, xi = s * -X_OUT, s * -X_IN
    d = CORNER * (1 if xi > xo else -1)        # corner cuts step toward the pad's middle
    region = Polygon([(xo, 10), (xo, Y_FRONT + CORNER), (xo + d, Y_FRONT), (xi - d, Y_FRONT), (xi, Y_FRONT + CORNER), (xi, 10)])
    p = region.difference(foot.buffer(GAP, join_style="mitre", mitre_limit=3))
    p = p.buffer(-2, join_style="mitre").buffer(2, join_style="mitre", mitre_limit=1.5)  # drop slivers, bevel acute corners
    if p.geom_type == "MultiPolygon":
        p = max(p.geoms, key=lambda g: g.area)
    return merge_straight(shapely.simplify(p, 0.2), foot)


def merge_straight(p, foot, deg=MERGE_DEG):
    """Drop vertices where the outline turns by less than deg (OCC can't chamfer across a near-straight joint),
    unless that would bring the pad within MIN_GAP of the case."""
    c = list(p.exterior.coords)[:-1]
    changed = True
    while changed:
        changed = False
        for i in range(len(c)):
            a, b, d = np.array(c[i - 1]), np.array(c[i]), np.array(c[(i + 1) % len(c)])
            u, v = b - a, d - b
            turn = np.degrees(np.arctan2(u[0] * v[1] - u[1] * v[0], u @ v))
            if abs(turn) < deg and Polygon(c[:i] + c[i + 1:]).distance(foot) >= MIN_GAP:
                del c[i]
                changed = True
                break
    return Polygon(c)


def pad(p, s):
    pts = list(shapely.geometry.polygon.orient(p, 1).exterior.coords)[:-1]   # CCW, so the extrude goes up
    body = extrude(BPolygon(*pts, align=None), amount=80, dir=(0, 0, 1))
    xo, xi, yb = s * -X_OUT, s * -X_IN, p.bounds[3]
    a, b, c = Vector(xo, yb, H_OUT), Vector(xi, yb, H_IN), Vector(xo, Y_FRONT, H_OUT - FRONT_DROP)
    n = (b - a).cross(c - a)
    if n.Z < 0:
        n = -n
    body = split(body, bisect_by=Plane(origin=a, z_dir=n), keep=Keep.BOTTOM)
    body = chamfer(body.faces().sort_by(Axis.Z)[-1].edges(), TOP_CHAMFER)
    body = chamfer(body.faces().sort_by(Axis.Z)[0].edges(), BOTTOM_CHAMFER)
    return body


def main():
    foot = footprint()
    for side, s in (("left", -1), ("right", 1)):
        p = plan(foot, s)
        export(pad(p, s), f"dactyl_wrist_rest_{side}")
        print(f"  {side}: plan {p.bounds[2]-p.bounds[0]:.1f} x {p.bounds[3]-p.bounds[1]:.1f} mm, "
              f"{len(p.exterior.coords)-1} edges, min gap to case {p.distance(foot):.2f} mm")


if __name__ == "__main__":
    main()
