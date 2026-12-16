"""Potion cork toppers for an engagement party.

Two flat symbols that get glued onto the flat top of each bottle's cork:
  - potion_heart.stl: red heart for the "health potions" (~35 needed)
  - potion_drop.stl:  blue water drop for the "mana potions" (~5 needed)

Single colour each: print hearts in red PLA and drops in blue PLA (pick the
AMS slot in Bambu Studio). Flat back goes on the bed and onto the cork; the top
edge is rounded ("pillowed") with a debossed shine mark for an RPG-icon look.

Run:  uv run models/potion_toppers/model.py
"""
import math
from pathlib import Path

from build123d import *  # noqa: F403
import trimesh

# --- the real object (from the user) ---
CORK_DIA = 50.8          # "about a 2in diameter, flat top"

# --- key dimensions (mm) ---
SYMBOL_HEIGHT = 34.0     # both symbols are this tall; leaves ~8 mm of cork showing all round
THICKNESS = 3.0          # total height off the cork
TOP_ROUND = 1.2          # fillet on the top edge (the pillowed look)
BOTTOM_CHAMFER = 0.4     # anti elephant-foot on the bed edge
TIP_ROUND = 1.2          # 2D rounding of the heart's point / drop's tip
SHINE = True             # debossed highlight arc on the upper-left
SHINE_DEPTH = 0.6
SHINE_WIDTH = 2.2

# heart = square rotated 45 deg + two circles on its upper edges.
# height = 1.561 * s, width = 1.707 * s
HEART_S = SYMBOL_HEIGHT / (1 / (2 * math.sqrt(2)) + 0.5 + 1 / math.sqrt(2))  # = H / 1.561
# drop = circle of radius R plus a tip at distance D above its centre
DROP_R = SYMBOL_HEIGHT / 3.0     # height = R + D
DROP_D = SYMBOL_HEIGHT - DROP_R  # D = 2R gives a classic drop (tip half-angle 30 deg)


def heart_outline() -> Sketch:
    s = HEART_S
    h = s / math.sqrt(2)
    c = s / (2 * math.sqrt(2))
    with BuildSketch() as sk:
        Polygon((0, -h), (h, 0), (0, h), (-h, 0))
        for x in (-c, c):
            with Locations((x, c)):
                Circle(s / 2)
        # soften the bottom point and the notch between the lobes
        tip = sk.vertices().sort_by(Axis.Y)[0]
        notch = sk.vertices().filter_by_position(Axis.X, -0.01, 0.01).sort_by(Axis.Y)[-1]
        fillet([tip], TIP_ROUND)
        fillet([notch], TIP_ROUND)
    return sk.sketch


def drop_outline() -> Sketch:
    r, d = DROP_R, DROP_D
    a = math.acos(r / d)  # angle between centre->tip and centre->tangent point
    t1 = (r * math.cos(math.pi / 2 - a), r * math.sin(math.pi / 2 - a))
    t2 = (-t1[0], t1[1])
    with BuildSketch() as sk:
        Circle(r)
        Polygon((0, d), t2, (0, 0), t1)
        fillet(sk.vertices().sort_by(Axis.Y)[-1:], TIP_ROUND)
    return sk.sketch


def make_symbol(outline: Sketch, shine_centre, shine_r, shine_from, shine_to) -> Part:
    # centre the outline on its bounding box so the part sits at the origin
    bb = outline.bounding_box()
    shift = Pos(-bb.center().X, -bb.center().Y)
    outline = shift * outline
    part = extrude(outline, THICKNESS)
    part = chamfer(part.faces().sort_by(Axis.Z)[0].edges(), BOTTOM_CHAMFER)
    part = fillet(part.faces().sort_by(Axis.Z)[-1].edges(), TOP_ROUND)
    if SHINE:
        arc = shift * CenterArc(shine_centre, shine_r, shine_from, shine_to - shine_from)
        with BuildSketch(Plane.XY.offset(THICKNESS - SHINE_DEPTH)) as cut:
            SlotArc(arc, SHINE_WIDTH)
        part -= extrude(cut.sketch, SHINE_DEPTH + 1)
    return part


# shine arcs sit inside the upper-left lobe / bulb, concentric with it
c = HEART_S / (2 * math.sqrt(2))
heart = make_symbol(heart_outline(), (-c, c), HEART_S / 2 - 3.6, 110, 170)
drop = make_symbol(drop_outline(), (0, 0), DROP_R - 3.6, 165, 230)

# --- export ---
out = Path(__file__).parent / "out"
out.mkdir(exist_ok=True)
for name, part in (("potion_heart", heart), ("potion_drop", drop)):
    stl = out / f"{name}.stl"
    export_stl(part, str(stl))
    # the tessellator leaves a zero-area sliver at the tip; drop it so the mesh is watertight
    m = trimesh.load(stl)
    m.update_faces(m.nondegenerate_faces())
    m.merge_vertices()
    m.remove_unreferenced_vertices()
    assert m.is_watertight, f"{name}: mesh not watertight"
    m.export(stl)
    export_step(part, str(out / f"{name}.step"))
    bb = part.bounding_box()
    print(f"{name}: {bb.size.X:.1f} x {bb.size.Y:.1f} x {bb.size.Z:.1f} mm, "
          f"volume {part.volume / 1000:.2f} cm3 (~{part.volume / 1000 * 1.24:.1f} g PLA solid)")
print(f"cork {CORK_DIA} mm -> margin ~{(CORK_DIA - SYMBOL_HEIGHT) / 2:.1f} mm each side")
