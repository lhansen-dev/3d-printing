"""Dactyl unibody (Cosmos export): split case + plate for the X2D, magnets instead of inserts.

Spec: dactyl-cad-mods.md (same folder).  Source: cosmotylunibody.step (untouched).
Run:  uv run projects/dactyl_keeb/mods.py
Writes out/{case,plate}_{left,right}.{step,stl}, out/holder.{step,stl}, out/previews/*.png, out/REPORT.md.

Coordinates stay in the assembled frame of the Cosmos export (plate Z 0..3, case Z 3..55),
so case and plate pockets line up 1:1. Bambu Studio drops each part onto the bed.
"""
from __future__ import annotations

import math
from pathlib import Path

from build123d import *  # noqa: F403

HERE = Path(__file__).resolve().parent
SRC = HERE / "cosmotylunibody.step"
OUT = HERE / "out"
PREV = OUT / "previews"

# --- printer / fit ---
MAX_XY = 250.0                 # each part must fit in this square (256 bed minus margin)

# --- case split ---
CASE_SPLIT_X0 = 0.0            # nominal cut: centre of the bridge
KEEPOUT_FROM_CUT = 5.0         # USB cutout / MCU holder must be at least this far from the cut
CUT_SHIFT = 12.0               # if not, move the cut this far away from them (spec: 10-15)

# --- seam pads (local thickening on the INSIDE of the bridge walls, never the top surface) ---
PAD_HALF_X = 10.0              # pads span split_x +/- this
FRONT_PAD = dict(y=(-21.0, -9.0), z_top=15.0, peg_yz=(-15.0, 9.0))   # front wall inner face ~Y -18.6
BACK_PAD = dict(y=(44.0, 56.5), z_top=18.0, peg_yz=(50.0, 10.0))     # back wall inner face ~Y 55.5
# --- alignment pegs (on the right half, holes in the left half), teardrop for support-free printing ---
PEG_D, PEG_L = 4.0, 6.0
PEG_HOLE_D, PEG_HOLE_DEPTH = 4.3, 6.5

# --- bolt lap shelves under the bridge (left = lower slab, right = upper slab) ---
SHELF_HALF_X = 12.0
FRONT_SHELF = dict(attach_y=-9.0, depth=12.0, sign=+1)   # grows +Y from the front pad
BACK_SHELF = dict(attach_y=44.0, depth=12.0, sign=-1)    # grows -Y from the back pad
SHELF_LOWER_T = 6.0            # left slab, holds the counterbored M3 head (top lowered by LAP_Z_GAP)
SHELF_UPPER_T = 6.0            # right slab, holds the side-entry nut slot (closed above and below)
LAP_GAP = 0.2                  # clearance where a slab passes the other half's pad
LAP_Z_GAP = 0.25               # vertical gap between the slabs: the upper one prints on support; the bolt closes it
BOLT_LEN = 8.0                 # M3 x 8 socket head
BOLT_HOLE_D = 3.4
HEAD_CBORE_D, HEAD_CBORE_DEPTH = 6.2, 3.2   # M3 socket head 5.5 x 3 -> flush with the case bottom
NUT_AF, NUT_CLR, NUT_DEPTH = 5.7, 0.2, 2.6   # nut slot: entered from the slab's free (inner) edge

# --- magnets ---
MAGNETS = {  # name: (diameter, pocket diameter, minimum boss OD)
    "5x2": (5.0, 5.25, 7.5),
    "4x2": (4.0, 4.25, 6.5),
}
MAGNET_T = 2.0
POCKET_DEPTH = 2.1
MIN_BEHIND = 0.6               # solid plastic behind every pocket
# Chosen boss sites (x, y). Matched to the nearest Cosmos boss within 2 mm.
SITES_5MM = [
    (-32.71, 72.92), (-93.86, 94.92), (-158.74, 9.64), (-70.84, -25.85), (-32.99, -33.35),  # left half
    (32.71, 72.92), (117.58, 89.19), (158.06, 73.10), (139.12, -11.20), (32.99, -33.35),    # right half
]
SITES_4MM_EXTRA = [(-128.98, -11.33), (89.00, -16.59)]   # added if the 4x2 fallback is used
# The right thumb-cluster corner has no Cosmos boss; add a mirror of the left one (the walls are symmetric).
ADD_MIRROR_BOSS_OF = (-32.99, -33.35)
INSERT_HOLE_D = 4.3            # Cosmos M3 insert hole (detection + fill)

# --- plate alignment nubs (on the plate, holes in the case) ---
NUB_D, NUB_H = 3.0, 2.0
NUB_HOLE_D, NUB_HOLE_DEPTH = 3.4, 2.3
NUB_OFFSET = 8.5               # nub centre to magnet centre (pocket edge to nub-hole edge >= 3 mm)
NUB_LOBE_D = 7.0               # small boss added next to the magnet boss to receive the nub
NUB_LOBE_TOP = 8.0             # same height as the Cosmos bosses
NUB_LOBE_LINK_W = 5.0
NUB_EDGE_MARGIN = 0.6          # lobe must stay this far inside the case footprint
SWITCH_KEEPOUT_BELOW = 5.0     # lobes stay out of this much space below every switch holder (MX housing + pins)
# 3-4 nubs per plate half: magnets to put a nub next to, in order of preference (spread to the corners).
# The first NUBS_PER_PIECE that have room get a nub.
NUBS_PER_PIECE = 4
NUB_AT = {
    "left": [(-158.74, 9.64), (-93.86, 94.92), (32.71, 72.92), (32.99, -33.35), (-32.99, -33.35), (-70.84, -25.85)],
    "right": [(117.58, 89.19), (158.06, 73.10), (139.12, -11.20)],
}

# --- plate split ---
PLATE_SPLIT_X = 45.0           # >= 25 mm from the case split
MIN_SEAM_OFFSET = 25.0
DOVETAIL_DEPTH = 15.0          # overlap across the seam
DOVETAIL_NECK, DOVETAIL_HEAD = 10.0, 16.0
DOVETAIL_PITCH = 34.0
DOVETAIL_EDGE_MARGIN = 6.0
DOVETAIL_CLR = 0.1             # per side, glue fit
PLATE_KEEP_HOLES: list[tuple[float, float]] = []   # plate holes to leave open (none: the holder is pegged now)

# --- nice!nano holder: printed pegs into the 3 raised Cosmos insert bosses (no screws, no inserts) ---
# The holder is sandwiched between the plate and those bosses, so the plate (held by magnets) keeps it up;
# the pegs only stop it sliding when the USB cable is plugged or pulled.
HOLDER_SCREW_HOLE_D = 3.4      # Cosmos holder screw holes (detected and filled)
HOLDER_PEG_D = 4.0             # into the 4.3 mm insert hole: 0.15 mm per side (3.9 a tad loose; 4.1 too tight, pegs snapped off in the bosses on removal, user 2026-12-04)
HOLDER_PEG_L = 4.0             # boss hole is 5 mm deep
HOLDER_PEG_TIP_CHAMFER = 0.5
HOLDER_NO_PEG_XY: list[tuple[float, float]] = []   # bosses to leave without a peg (none: magnet idea dropped)
# The board (SuperMini nRF52840 clone) rattled in the Cosmos tray (user 2026-12-04). Measured Cosmos tray:
# rails' inner faces at X -149.49 / -131.25 (18.24 apart), board rests on the floor at Z 6.3, corner lips
# underside at Z 8.05 (1.75 mm gap), lips at Y 49.16..50.66 and 78.93..80.43.
# Tighten width and height; length unchanged.
HOLDER_RAIL_INNER_X = (-149.49, -131.25)
HOLDER_RAIL_Y = (49.16, 80.43)
HOLDER_RAIL_Z = (5.8, 8.05)
HOLDER_WIDTH_SHRINK = 0.2      # total, 0.1 per side -> 18.04 mm
HOLDER_LIPS = [((-150.89, -148.64), (49.16, 50.66)), ((-150.89, -148.64), (78.93, 80.43)),
               ((-132.1, -129.85), (49.16, 50.66)), ((-132.1, -129.85), (78.93, 80.43))]
# v4: the corner lips (Z 7.85-9.07, 0.75 mm over the board) covered the two end pin holes on each side, and the
# front wall (top Z 8.57) stood above the board right next to the front pins, so wires couldn't be soldered
# there (user 2026-12-05). Remove the lips completely and cut the front wall down below the board's top face; it
# still stops the board sliding forward when the USB cable goes in. The board is held down by the 18 wires
# (a dab of hot glue if needed), so it can rattle a little until it's wired.
HOLDER_FRONT_WALL_TOP = 7.3    # board rests on Z 6.3; 1.0 mm of wall still catches its front edge
# The Cosmos floor slots under the two pin rows (X ranges below, Y 54.2..77.4) miss the 2 pins at each end
# (user 2026-12-04). Extend them over all 12 pins. v4: through slots from the front wall out through the USB
# end (user 2026-12-05); the rails stay joined through the front wall, the side tabs and the far-tab arm.
HOLDER_PIN_SLOT_X = [(-149.39, -146.72), (-134.02, -131.35)]
HOLDER_PIN_POCKET_Y = (49.1, 83.0)   # v4: from the front wall face (Y 49.06) out through the USB end, so no end pin is covered
HOLDER_PIN_POCKET_SKIN = 0.0   # v4: through slots, open to the bottom (user 2026-12-05); was a 0.9 mm skin
# Cosmos joins the far tab to the tray with a ~0.1 mm sliver along the case wall, which doesn't print.
# Bridge it inside the wall (the case's inner face is at Y 82.8-83.0 there): (x0, x1, y0, y1).
# v3: the 1.7 x 2.7 mm arm was too flimsy (user 2026-12-04). Widened inwards (-Y) to 5.6 mm and raised to the
# tab top (Z 6.4), plus a wide joint into the tab. The case is empty at Y < 82.7, Z < 11 here (measured).
HOLDER_TAB_BRIDGES = [(-130.5, -117.5, 77.0, 82.6), (-121.4, -115.0, 77.0, 84.5)]
HOLDER_TAB_BRIDGE_TOP = 6.4

# --- export ---
STL_TOL, STL_ANG = 0.02, 0.15
BIG = 1000.0

# ----------------------------------------------------------------------------------------
report: list[str] = []


def log(msg=""):
    print(msg)
    report.append(msg)


def zcyl(x, y, z0, z1, d):
    return Pos(x, y, z0) * Cylinder(d / 2, z1 - z0, align=(Align.CENTER, Align.CENTER, Align.MIN))


def box(x0, x1, y0, y1, z0, z1):
    x0, x1, y0, y1, z0, z1 = min(x0, x1), max(x0, x1), min(y0, y1), max(y0, y1), min(z0, z1), max(z0, z1)
    return Pos(x0, y0, z0) * Box(x1 - x0, y1 - y0, z1 - z0, align=(Align.MIN,) * 3)


def teardrop_x(d, x0, x1, y, z, up=False, down=False):
    """Prism along X with a circular section, plus 45 deg points up/down so it prints without support."""
    r = d / 2
    lo, hi = min(x0, x1), max(x0, x1)
    s = Pos((lo + hi) / 2, y, z) * Rot(0, 90, 0) * Cylinder(r, hi - lo)
    for on, sgn in ((up, 1), (down, -1)):
        if on:  # square of side r, rotated 45 deg: corners at the 45 deg tangent points and the tip
            s += Pos((lo + hi) / 2, y, z + sgn * r * math.sqrt(2) / 2) * Rot(45, 0, 0) * Box(hi - lo, r, r)
    return s


def vol(shape):
    """Volume of a boolean result; build123d returns None/empty for an empty result."""
    return 0.0 if shape is None else sum(s.volume for s in shape.solids())


def one_solid(shape, what):
    sols = shape.solids()
    if len(sols) != 1:
        vols = sorted((round(s.volume, 1) for s in sols), reverse=True)
        raise RuntimeError(f"{what}: expected 1 solid, got {len(sols)} (volumes {vols})")
    return sols[0]


def near(p, q, tol):
    return math.hypot(p[0] - q[0], p[1] - q[1]) <= tol


def bbox_str(s):
    b = s.bounding_box()
    return (f"X[{b.min.X:.1f}, {b.max.X:.1f}] Y[{b.min.Y:.1f}, {b.max.Y:.1f}] Z[{b.min.Z:.1f}, {b.max.Z:.1f}]"
            f" = {b.size.X:.1f} x {b.size.Y:.1f} x {b.size.Z:.1f} mm")


# ----------------------------------------------------------------------------------------
def load():
    asm = import_step(str(SRC))
    parts = {c.label: c for c in asm.children}
    return parts


def find_bosses(screw_attachments):
    """Each Cosmos screw attachment: centre from its insert-hole axis, Z range, solid."""
    bosses = []
    for s in screw_attachments.solids():
        hole = [f for f in s.faces()
                if f.geom_type == GeomType.CYLINDER and abs(f.radius - INSERT_HOLE_D / 2) < 0.02][0]
        b = hole.bounding_box()
        bosses.append(dict(xy=(b.center().X, b.center().Y), z0=b.min.Z, z1=b.max.Z, solid=s))
    return bosses


def main():
    OUT.mkdir(exist_ok=True)
    PREV.mkdir(exist_ok=True)
    P = load()
    plate0 = P["Bottom_Plate"]
    mcu = P["Microcontroller_Holder"]
    plate_top_z = plate0.bounding_box().max.Z
    plate_t = plate_top_z - plate0.bounding_box().min.Z

    log("# Dactyl unibody: CAD mods report")
    log()
    log(f"Source: `{SRC.name}` (Cosmos export, unchanged). Generated by `mods.py`.")
    log("All parts are in the assembled coordinate frame (plate Z 0-3, case from Z 3).")
    log()

    # ---------- case = walls + web + switch holders + screw attachments ----------
    case = P["Walls"].fuse(P["Web"], *P["Switch_Holders"].solids(), *P["Screw_Attachments"].solids()).clean()
    case = one_solid(case, "fused case")
    case_orig = case
    bosses = find_bosses(P["Screw_Attachments"])
    floor_z = min(b["z0"] for b in bosses)   # case bottom face = plate top
    assert abs(floor_z - plate_top_z) < 0.05

    # USB cutout: the only cylindrical faces of the Walls body (a stadium slot)
    usb_faces = [f for f in P["Walls"].faces() if f.geom_type == GeomType.CYLINDER]
    usb_bb = Compound(usb_faces).bounding_box()
    mcu_bb = mcu.bounding_box()

    # ---------- Task 1.2: choose the cut ----------
    def gap_to(bb, x):
        if bb.min.X <= x <= bb.max.X:
            return 0.0
        return min(abs(x - bb.min.X), abs(x - bb.max.X))

    split_x = CASE_SPLIT_X0
    for name, bb in (("USB cutout", usb_bb), ("nice!nano holder", mcu_bb)):
        g = gap_to(bb, split_x)
        if g < KEEPOUT_FROM_CUT:
            centre = (bb.min.X + bb.max.X) / 2
            split_x += -CUT_SHIFT if centre > split_x else CUT_SHIFT
            log(f"Cut moved {CUT_SHIFT} mm away from the {name}.")
    usb_gap, mcu_gap = gap_to(usb_bb, split_x), gap_to(mcu_bb, split_x)
    assert usb_gap >= KEEPOUT_FROM_CUT and mcu_gap >= KEEPOUT_FROM_CUT

    # ---------- Task 2: magnets ----------
    # add the mirrored boss for the right thumb corner
    src = [b for b in bosses if near(b["xy"], ADD_MIRROR_BOSS_OF, 2.0)][0]
    new_boss = src["solid"].mirror(Plane.YZ)
    case = one_solid(case.fuse(new_boss), "case + mirrored boss")
    bosses.append(dict(xy=(-src["xy"][0], src["xy"][1]), z0=src["z0"], z1=src["z1"], solid=new_boss, added=True))

    plate_level = [b for b in bosses if abs(b["z0"] - floor_z) < 0.05]
    raised = [b for b in bosses if abs(b["z0"] - floor_z) >= 0.05]

    # footprint of the case = outline of the plate's top face
    top = max((f for f in plate0.faces() if f.geom_type == GeomType.PLANE
               and abs(f.center().Z - plate_top_z) < 1e-3), key=lambda f: f.area)
    footprint = Face(top.outer_wire())

    def ring_ok(xy, pocket_d, min_od):
        """Is there plastic all round the pocket out to min_od, at the pocket's height?"""
        ring = zcyl(*xy, floor_z, floor_z + POCKET_DEPTH, min_od) - zcyl(*xy, floor_z - 1, floor_z + 5, pocket_d)
        missing = vol(ring - case)
        return missing < 0.05, missing

    def pick(sites):
        out = []
        for s in sites:
            m = [b for b in plate_level if near(b["xy"], s, 2.0)]
            if not m:
                raise RuntimeError(f"no plate-level boss near magnet site {s}")
            out.append(m[0])
        return out

    chosen = pick(SITES_5MM)
    _, pd5, od5 = MAGNETS["5x2"]
    need = [b for b in chosen if not ring_ok(b["xy"], pd5, od5)[0]]
    if len(need) > len(chosen) / 3:
        size = "4x2"
        chosen = pick(SITES_5MM + SITES_4MM_EXTRA)
        why = f"{len(need)} of {len(chosen)} 5x2 sites would need thickening (> 1/3)"
    else:
        size = "5x2"
        why = (f"{len(need)} of {len(chosen)} chosen bosses need thickening for 5x2 (limit is 1/3). "
               f"Cosmos bosses measure 8.2 mm OD at their narrowest; the minimum is {od5} mm.")
    mag_d, pocket_d, min_od = MAGNETS[size]
    chosen_ids = {id(b) for b in chosen}
    unused = [b for b in plate_level if id(b) not in chosen_ids]

    # fill every plate-level insert hole (magnet sites get re-pocketed; unused ones become solid)
    fills = [zcyl(*b["xy"], b["z0"], b["z1"], INSERT_HOLE_D + 0.1) for b in plate_level]
    case = one_solid(case.fuse(*fills), "case with filled insert holes")

    thickened = []
    for b in chosen:
        ok, missing = ring_ok(b["xy"], pocket_d, min_od)
        if not ok:   # thicken: full min-OD collar, clipped to the case footprint so the outside is unchanged
            collar = zcyl(*b["xy"], floor_z, b["z1"], min_od) & extrude(footprint, amount=BIG)
            case = one_solid(case.fuse(collar), "thickened boss")
            thickened.append((b["xy"], missing))

    # ---------- Task 3: nub lobes in the case ----------
    keepout = []
    for sh in P["Switch_Holders"].solids():
        bb = sh.bounding_box()
        keepout.append(box(bb.min.X, bb.max.X, bb.min.Y, bb.max.Y, bb.min.Z - SWITCH_KEEPOUT_BELOW, bb.max.Z))
    keepout = Compound(keepout)
    inner_fp = extrude(offset(footprint, -NUB_EDGE_MARGIN), amount=BIG, both=True)

    def plate_piece_of(x):
        return "left" if x < PLATE_SPLIT_X else "right"

    nub_sites = []   # (xy, piece, magnet xy)
    lobes = []
    for piece, mags in NUB_AT.items():
        placed = 0
        for mxy in mags:
            if placed >= NUBS_PER_PIECE:
                break
            best = None
            for k in range(24):
                a = math.radians(15 * k)
                c = (mxy[0] + NUB_OFFSET * math.cos(a), mxy[1] + NUB_OFFSET * math.sin(a))
                if plate_piece_of(c[0]) != piece:
                    continue
                if abs(c[0] - split_x) < NUB_LOBE_D / 2 + PAD_HALF_X + 1:   # keep off the case seam
                    continue
                if PLATE_SPLIT_X - 4 < c[0] < PLATE_SPLIT_X + DOVETAIL_DEPTH + 4:  # keep off the dovetails
                    continue
                link = (Pos((mxy[0] + c[0]) / 2, (mxy[1] + c[1]) / 2, floor_z) * Rot(0, 0, math.degrees(a))
                        * Box(NUB_OFFSET, NUB_LOBE_LINK_W, NUB_LOBE_TOP - floor_z,
                              align=(Align.CENTER, Align.CENTER, Align.MIN)))
                lobe = zcyl(*c, floor_z, NUB_LOBE_TOP, NUB_LOBE_D) + link
                if vol(lobe - inner_fp) > 0.01:
                    continue
                if vol(lobe & keepout) > 0.01:
                    continue
                if any(near(c, b["xy"], pocket_d / 2 + NUB_HOLE_D / 2 + 3) for b in chosen):
                    continue
                score = vol(lobe & case)   # prefer hugging existing walls/bosses
                if best is None or score > best[0]:
                    best = (score, c, lobe)
            if best is None:
                print(f"  no room for a nub next to magnet {mxy}, trying the next one")
                continue
            placed += 1
            nub_sites.append((best[1], piece, mxy))
            lobes.append(best[2])
    case = one_solid(case.fuse(*lobes), "case + nub lobes")

    # pockets and nub holes (case side)
    cuts = [zcyl(*b["xy"], floor_z - 1, floor_z + POCKET_DEPTH, pocket_d) for b in chosen]
    cuts += [zcyl(*c, floor_z - 1, floor_z + NUB_HOLE_DEPTH, NUB_HOLE_D) for c, _, _ in nub_sites]
    case = one_solid(case.cut(*cuts), "case with pockets")
    for b in chosen:
        assert b["z1"] - (floor_z + POCKET_DEPTH) >= MIN_BEHIND

    # ---------- Task 1.4: seam pads ----------
    pads = [box(split_x - PAD_HALF_X, split_x + PAD_HALF_X, *p["y"], floor_z, p["z_top"])
            for p in (FRONT_PAD, BACK_PAD)]
    for p in pads:   # pads must stay inside the footprint (never touch the outside)
        assert vol(p - extrude(footprint, amount=BIG, both=True)) < 0.01, "pad pokes outside the case"
    case = one_solid(case.fuse(*pads), "case + seam pads")

    # ---------- split ----------
    left = one_solid(case & box(-BIG, split_x, -BIG, BIG, -BIG, BIG), "left half")
    right = one_solid(case & box(split_x, BIG, -BIG, BIG, -BIG, BIG), "right half")

    # lap shelves + bolts
    z_mid = floor_z + SHELF_LOWER_T
    z_top = z_mid + SHELF_UPPER_T
    bolt_xy = []
    for sh in (FRONT_SHELF, BACK_SHELF):
        ya, yb = sh["attach_y"], sh["attach_y"] + sh["sign"] * sh["depth"]
        gap_y = (ya - sh["sign"] * 0.01, ya + sh["sign"] * LAP_GAP)
        lo = box(split_x - SHELF_HALF_X, split_x + SHELF_HALF_X, ya, yb, floor_z, z_mid - LAP_Z_GAP)
        lo -= box(split_x, split_x + SHELF_HALF_X + 1, *gap_y, floor_z - 1, z_top + 1)
        hi = box(split_x - SHELF_HALF_X, split_x + SHELF_HALF_X, ya, yb, z_mid, z_top)
        hi -= box(split_x - SHELF_HALF_X - 1, split_x, *gap_y, floor_z - 1, z_top + 1)
        # the slab that crosses into the other half must not hit that half's pad
        left = one_solid(left.fuse(lo), "left + lower slab")
        right = one_solid(right.fuse(hi), "right + upper slab")
        b = (split_x, (ya + yb) / 2)
        bolt_xy.append(b)
        hole = zcyl(*b, floor_z - 1, z_top + 1, BOLT_HOLE_D)
        left = left - hole - zcyl(*b, floor_z - 1, floor_z + HEAD_CBORE_DEPTH, HEAD_CBORE_D)
        # side-entry nut slot, centred in the upper slab's thickness, open towards the slab's free edge
        # (inside the bridge), closed above and below so the nut stays put with the case in any orientation
        af = NUT_AF + NUT_CLR
        hexf = RegularPolygon(af / 2 / math.cos(math.radians(30)), 6)
        if hexf.bounding_box().size.X > af + 0.01:   # flats must face +-X so the nut slides along Y
            hexf = Rot(0, 0, 30) * hexf
        zs = z_mid + (SHELF_UPPER_T - NUT_DEPTH) / 2
        slot = Pos(*b, zs) * extrude(hexf, amount=NUT_DEPTH)
        slot += box(b[0] - af / 2, b[0] + af / 2, b[1], yb + sh["sign"] * 1.0, zs, zs + NUT_DEPTH)
        right = right - hole - slot
        bolt_tip = floor_z + HEAD_CBORE_DEPTH + BOLT_LEN
        assert bolt_tip >= zs + NUT_DEPTH, "bolt too short to pass through the nut"
        assert zs - z_mid >= 1.0 and z_top - (zs + NUT_DEPTH) >= 1.0, "nut slot walls too thin"
    left = one_solid(left, "left after bolts")
    right = one_solid(right, "right after bolts")
    assert vol(left & right) < 0.01, "halves overlap"

    # pegs: on the right half, holes in the left half
    for p in (FRONT_PAD, BACK_PAD):
        y, z = p["peg_yz"]
        peg = teardrop_x(PEG_D, split_x - PEG_L, split_x + 0.5, y, z, down=True)
        right = one_solid(right.fuse(peg), "right + peg")
        left = one_solid(left - teardrop_x(PEG_HOLE_D, split_x - PEG_HOLE_DEPTH, split_x + 1, y, z,
                                           up=True, down=True), "left - peg hole")

    # ---------- plate ----------
    plate = plate0
    plate_holes = []
    for f in plate0.faces():
        if f.geom_type == GeomType.CYLINDER:
            c = f.bounding_box().center()
            plate_holes.append((c.X, c.Y))
    fill_pl = [zcyl(*h, 0.0, plate_top_z, 6.6) for h in plate_holes
               if not any(near(h, k, 1.0) for k in PLATE_KEEP_HOLES)]
    plate = one_solid(plate.fuse(*fill_pl) & extrude(footprint, amount=-BIG, both=True), "plate filled")
    assert plate_t - POCKET_DEPTH >= MIN_BEHIND, "plate too thin behind pocket: add pads"
    plate = plate - [zcyl(*b["xy"], plate_top_z - POCKET_DEPTH, plate_top_z + 1, pocket_d) for b in chosen]
    plate = one_solid(plate.fuse(*[zcyl(*c, plate_top_z - 0.01, plate_top_z + NUB_H, NUB_D)
                                   for c, _, _ in nub_sites]), "plate + nubs")

    # dovetails: tails on the left piece, sockets in the right piece
    xp = PLATE_SPLIT_X
    assert abs(xp - split_x) >= MIN_SEAM_OFFSET
    sec = plate & box(xp, xp + DOVETAIL_DEPTH, -BIG, BIG, -BIG, BIG)
    tails = []
    for seg in sec.solids():
        bb = seg.bounding_box()
        y0, y1 = bb.min.Y + DOVETAIL_EDGE_MARGIN + DOVETAIL_HEAD / 2, bb.max.Y - DOVETAIL_EDGE_MARGIN - DOVETAIL_HEAD / 2
        n = max(1, int((y1 - y0) // DOVETAIL_PITCH) + 1)
        for i in range(n):
            yc = (y0 + y1) / 2 if n == 1 else y0 + i * (y1 - y0) / (n - 1)
            pts = [(xp - 1, yc - DOVETAIL_NECK / 2), (xp, yc - DOVETAIL_NECK / 2),
                   (xp + DOVETAIL_DEPTH, yc - DOVETAIL_HEAD / 2), (xp + DOVETAIL_DEPTH, yc + DOVETAIL_HEAD / 2),
                   (xp, yc + DOVETAIL_NECK / 2), (xp - 1, yc + DOVETAIL_NECK / 2)]
            f = make_face(Polyline(*pts, close=True))
            t = Pos(0, 0, -1) * extrude(f, amount=plate_t + 2)
            t_in = Pos(0, 0, 0.5) * extrude(f, amount=plate_t - 1)   # within the plate thickness
            if vol(t_in & box(xp, BIG, -BIG, BIG, -BIG, BIG) - plate) > 0.01:
                continue   # tail would hang off the plate outline
            tails.append(f)
    tail_solid = Pos(0, 0, -1) * extrude(Compound(tails), amount=plate_t + 2)
    socket = Pos(0, 0, -1) * extrude(Compound([offset(f, DOVETAIL_CLR, kind=Kind.INTERSECTION) for f in tails]),
                                     amount=plate_t + 2)
    plate_left = one_solid((plate & box(-BIG, xp, -BIG, BIG, -BIG, BIG)).fuse(plate & tail_solid), "plate left")
    plate_right = one_solid(plate & box(xp, BIG, -BIG, BIG, -BIG, BIG) - socket, "plate right")

    # ---------- nice!nano holder: fill the screw holes, add pegs ----------
    holder = mcu
    hfills = []
    for f in mcu.faces():
        b = f.bounding_box()
        xy = (b.center().X, b.center().Y)
        if not any(near(xy, r["xy"], 1.0) for r in raised):
            continue
        if f.geom_type == GeomType.CYLINDER and abs(b.size.X - HOLDER_SCREW_HOLE_D) < 0.05:
            hfills.append(zcyl(*xy, b.min.Z, b.max.Z, HOLDER_SCREW_HOLE_D + 0.05))
        elif f.geom_type == GeomType.CONE:   # countersink: fill to its widest diameter
            hfills.append(zcyl(*xy, b.min.Z, b.max.Z, b.size.X))
    holder = one_solid(holder.fuse(*hfills), "holder with filled screw holes")
    # fills must stay inside the holder's footprint (its bottom is several faces: main body + tabs)
    holder_fp = Compound([extrude(Face(f.outer_wire()), amount=BIG) for f in mcu.faces()
                          if f.geom_type == GeomType.PLANE and abs(f.center().Z - mcu_bb.min.Z) < 1e-3])
    assert vol(Compound(hfills) - holder_fp) < 0.01, "hole fill pokes outside the holder"
    hb = holder.bounding_box()
    holder = one_solid(holder.fuse(*[box(x0, x1, y0, y1, hb.min.Z, HOLDER_TAB_BRIDGE_TOP)
                                     for x0, x1, y0, y1 in HOLDER_TAB_BRIDGES]), "holder + tab bridge")
    holder = one_solid(holder - Compound([box(x0, x1, *HOLDER_PIN_POCKET_Y, hb.min.Z + HOLDER_PIN_POCKET_SKIN - (1 if HOLDER_PIN_POCKET_SKIN == 0 else 0), 6.45)
                                          for x0, x1 in HOLDER_PIN_SLOT_X]), "holder - pin pockets")
    s = HOLDER_WIDTH_SHRINK / 2
    (xl, xr), (ry0, ry1), (rz0, rz1) = HOLDER_RAIL_INNER_X, HOLDER_RAIL_Y, HOLDER_RAIL_Z
    tighten = [box(xl - 0.05, xl + s, ry0, ry1, rz0, rz1), box(xr - s, xr + 0.05, ry0, ry1, rz0, rz1)]
    holder = one_solid(holder.fuse(*tighten), "holder, tighter board pocket")
    xin0, xin1 = xl + s, xr - s   # rail faces after tightening
    clear = [box(xin0, xin1, HOLDER_RAIL_Y[0] - 2.6, HOLDER_RAIL_Y[0] + 0.05, HOLDER_FRONT_WALL_TOP, 12.0)]
    for (x0, x1), (y0, y1) in HOLDER_LIPS:
        clear.append(box(x0 - 0.1, x1 + 0.1, y0 - 0.1, y1 + 0.1, rz1 + 0.03, 12.0))   # lip above the rail
        ox = (xin0, x1 + 0.1) if x1 < (xin0 + xin1) / 2 else (x0 - 0.1, xin1)          # overhang over the board
        clear.append(box(*ox, y0 - 0.1, y1 + 0.1, rz0 + 0.51, 12.0))
    holder = one_solid(holder - Compound(clear), "holder, lips removed and front wall lowered")
    holder_pegs = []
    for r in raised:
        if any(near(r["xy"], q, 1.0) for q in HOLDER_NO_PEG_XY):
            continue
        z0 = r["z0"]   # boss bottom = holder top at this spot
        z1 = z0 + HOLDER_PEG_L
        peg = zcyl(*r["xy"], z0 - 0.01, z1 - HOLDER_PEG_TIP_CHAMFER, HOLDER_PEG_D)
        peg += Pos(*r["xy"], z1 - HOLDER_PEG_TIP_CHAMFER) * Cone(
            HOLDER_PEG_D / 2, HOLDER_PEG_D / 2 - HOLDER_PEG_TIP_CHAMFER, HOLDER_PEG_TIP_CHAMFER,
            align=(Align.CENTER, Align.CENTER, Align.MIN))
        assert z1 <= r["z1"], "holder peg longer than the boss hole"
        holder_pegs.append(peg)
    holder = one_solid(holder.fuse(*holder_pegs), "holder + pegs")

    parts = {"case_left": left, "case_right": right, "plate_left": plate_left, "plate_right": plate_right,
             "holder": holder}

    # ---------- export ----------
    for name, s in parts.items():
        export_step(s, str(OUT / f"{name}.step"))
        export_stl(s, str(OUT / f"{name}.stl"), tolerance=STL_TOL, angular_tolerance=STL_ANG)

    # ---------- verification ----------
    log("## Verification")
    log()
    ok_all = True
    reimported = {}
    for name in parts:
        r = import_step(str(OUT / f"{name}.step"))
        sols = r.solids()
        valid = len(sols) == 1 and sols[0].is_valid
        bb = sols[0].bounding_box()
        fits = bb.size.X <= MAX_XY and bb.size.Y <= MAX_XY
        ok_all &= valid and fits
        reimported[name] = sols[0]
        log(f"- `{name}.step`: {len(sols)} solid, valid={valid}, fits {MAX_XY:.0f}x{MAX_XY:.0f}: {fits}")

    def pockets_in(s, z_open):
        res = []
        for f in s.faces():
            if f.geom_type == GeomType.CYLINDER and abs(f.radius - pocket_d / 2) < 0.01:
                b = f.bounding_box()
                if abs(b.min.Z - z_open) < 0.05 or abs(b.max.Z - z_open) < 0.05:
                    res.append((b.center().X, b.center().Y))
        return res

    case_p = pockets_in(reimported["case_left"], floor_z) + pockets_in(reimported["case_right"], floor_z)
    plate_p = pockets_in(reimported["plate_left"], plate_top_z) + pockets_in(reimported["plate_right"], plate_top_z)
    worst = max(min(math.hypot(c[0] - p[0], c[1] - p[1]) for p in plate_p) for c in case_p)
    pk_ok = len(case_p) == len(chosen) == len(plate_p) and worst <= 0.1
    ok_all &= pk_ok
    log(f"- magnet pockets: case {len(case_p)}, plate {len(plate_p)}, worst XY offset {worst:.4f} mm: "
        f"{'OK' if pk_ok else 'FAIL'}")
    R = reimported
    clash = {"case_left & case_right": vol(R["case_left"] & R["case_right"]),
             "plate_left & plate_right": vol(R["plate_left"] & R["plate_right"]),
             "plates & cases (assembled)": sum(vol(R[p] & R[c]) for p in ("plate_left", "plate_right")
                                               for c in ("case_left", "case_right")),
             # minus the sliver already in the Cosmos export (holder edge touching the left wall, ~0.01 mm^3)
             "holder (with pegs) & cases, beyond what the original holder had":
                 sum(vol(R["holder"] & R[c]) - vol(mcu & R[c]) for c in ("case_left", "case_right")),
             "holder & plates": sum(vol(R["holder"] & R[p]) for p in ("plate_left", "plate_right"))}
    for k, v in clash.items():
        ok_all &= v < 0.01
        log(f"- interference {k}: {v:.4f} mm^3")
    cut_slab = box(split_x - KEEPOUT_FROM_CUT, split_x + KEEPOUT_FROM_CUT, -BIG, BIG, -BIG, BIG)
    mcu_hit = vol(cut_slab & mcu)
    log(f"- cut at X={split_x:.1f}: USB cutout {usb_gap:.1f} mm away, nice!nano holder {mcu_gap:.1f} mm away; "
        f"holder volume within +/-{KEEPOUT_FROM_CUT} mm of the cut: {mcu_hit:.3f} mm^3")
    # top surface unchanged: everything above the shelves/pads must be identical to the original
    zcap = max(FRONT_PAD["z_top"], BACK_PAD["z_top"], z_top) + 0.5
    above = box(-BIG, BIG, -BIG, BIG, zcap, BIG)
    new_above, old_above = left.fuse(right) & above, case_orig & above
    dv = vol(new_above - old_above) + vol(old_above - new_above)   # added + removed, so they can't cancel
    log(f"- case above Z={zcap:.1f} (top surface, switch holders) volume change vs original: {dv:.4f} mm^3")
    log(f"- overall: {'PASS' if ok_all else 'FAIL'}")
    log()

    # ---------- report body ----------
    log("## Split positions")
    log()
    log(f"- **Case:** X = {split_x:.1f} (bridge centre). USB cutout spans X {usb_bb.min.X:.1f}..{usb_bb.max.X:.1f}, "
        f"nice!nano holder X {mcu_bb.min.X:.1f}..{mcu_bb.max.X:.1f}. Both sit at the far left end, "
        f"not on the bridge, so the cut did not need to move.")
    log(f"- **Plate:** X = {xp:.1f} ({abs(xp - split_x):.0f} mm from the case seam), joined by {len(tails)} glued "
        f"dovetails ({DOVETAIL_DEPTH:.0f} mm deep, neck {DOVETAIL_NECK:.0f} / head {DOVETAIL_HEAD:.0f} mm, "
        f"{DOVETAIL_CLR} mm per side clearance). Underside stays flat.")
    log()
    log("## Bounding boxes (assembled frame)")
    log()
    for name, s in parts.items():
        log(f"- `{name}`: {bbox_str(s)}")
    log()
    log("## Magnets")
    log()
    log(f"- **Size: {size} mm** (pocket {pocket_d} mm dia x {POCKET_DEPTH} mm deep). {why}")
    log(f"- **{len(chosen)} locations**, the same XY in case and plate:")
    log()
    log("| # | half | X | Y | note |")
    log("|---|---|---|---|---|")
    for i, b in enumerate(sorted(chosen, key=lambda b: (b["xy"][0] > split_x, math.atan2(b["xy"][1] - 30, b["xy"][0]))), 1):
        note = "new boss (mirror of left thumb-corner boss)" if b.get("added") else "Cosmos boss"
        log(f"| {i} | {'left' if b['xy'][0] < split_x else 'right'} | {b['xy'][0]:.2f} | {b['xy'][1]:.2f} | {note} |")
    log()
    log(f"- Case pockets open at the boss bottom (Z {floor_z:.1f}); {min(b['z1'] for b in chosen) - floor_z - POCKET_DEPTH:.1f} mm "
        f"of plastic behind. Plate pockets open at the plate top; {plate_t - POCKET_DEPTH:.1f} mm behind "
        f"(>= {MIN_BEHIND}), so no plate pads were needed.")
    log("- Insert holes at the magnet sites were filled before pocketing, and the plate's countersunk "
        "through-holes there were filled, so the magnets are hidden.")
    log(f"- Thickened bosses: {', '.join(f'({x:.1f}, {y:.1f})' for (x, y), _ in thickened) or 'none'}.")
    log(f"- Unused Cosmos bosses, **filled solid** (no hole): "
        + ", ".join(f"({b['xy'][0]:.1f}, {b['xy'][1]:.1f})" for b in unused) + ".")
    filled_pl = [h for h in plate_holes if not any(near(h, k, 1.0) for k in PLATE_KEEP_HOLES)
                 and not any(near(h, b["xy"], 2.5) for b in chosen)]
    log(f"- Other plate screw holes, **filled**: " + ", ".join(f"({x:.1f}, {y:.1f})" for x, y in filled_pl)
        + ". The hole at (158.7, 22.9) had no matching boss in the export.")
    log(f"- The {len(raised)} raised bosses that held the nice!nano holder with screws, at "
        + ", ".join(f"({b['xy'][0]:.1f}, {b['xy'][1]:.1f})" for b in raised)
        + f" (Z {raised[0]['z0']:.1f}-{raised[0]['z1']:.1f}), are **unchanged**: their {INSERT_HOLE_D} mm holes now "
        "take the holder's pegs (see below).")
    log()
    log("## nice!nano holder")
    log()
    log(f"- `holder` replaces `cosmotyl-holderunibody.stl`. Its {len(hfills)} screw-hole features (the Ø3.4 holes and "
        f"their countersinks) are filled, and there's a Ø{HOLDER_PEG_D} x {HOLDER_PEG_L} mm peg on top of each, "
        f"with a {HOLDER_PEG_TIP_CHAMFER} mm chamfered tip, which goes into the boss's {INSERT_HOLE_D} mm hole "
        f"({(INSERT_HOLE_D - HOLDER_PEG_D) / 2:.2f} mm per side). The far tab is now joined to the "
        f"tray by a solid arm, {HOLDER_TAB_BRIDGES[0][3] - HOLDER_TAB_BRIDGES[0][2]:.1f} mm wide and up to Z "
        f"{HOLDER_TAB_BRIDGE_TOP} (Cosmos had a ~0.1 mm sliver that doesn't print, and v2's 1.7 mm arm was flimsy). The floor slots under the pin rows "
        f"are extended as through slots over Y {HOLDER_PIN_POCKET_Y[0]}..{HOLDER_PIN_POCKET_Y[1]}, so all 12 pins "
        f"per side are clear. The board pocket is {HOLDER_WIDTH_SHRINK} mm narrower (rails "
        f"{HOLDER_RAIL_INNER_X[1] - HOLDER_RAIL_INNER_X[0] - HOLDER_WIDTH_SHRINK:.2f} mm apart) because the board "
        f"rattled. The four corner lips are gone and the front wall is cut down to Z {HOLDER_FRONT_WALL_TOP} (board "
        f"floor Z 6.3), so every pin hole can be soldered from above; the wires hold the board down.")
    log(f"- The holder sits between the plate (top Z {plate_top_z:.1f}) and the bosses (bottom Z {raised[0]['z0']:.1f}), "
        f"so the magnet-held plate keeps it up. The pegs stop it sliding when the USB cable goes in or out.")
    log()
    log("## Plate alignment nubs")
    log()
    log(f"- {NUB_D} mm dia x {NUB_H} mm on the plate top; holes {NUB_HOLE_D} x {NUB_HOLE_DEPTH} mm deep in the case.")
    log("- The case's bottom edge is only ~3 mm thick, too thin for a 3.4 mm hole, so each nub hole sits in a small "
        f"{NUB_LOBE_D:.0f} mm lobe joined to the neighbouring magnet boss (inside the case, Z {floor_z:.0f}-{NUB_LOBE_TOP:.0f}).")
    for piece in ("left", "right"):
        s = [c for c, p, _ in nub_sites if p == piece]
        log(f"- plate_{piece}: {len(s)} nubs at " + ", ".join(f"({x:.1f}, {y:.1f})" for x, y in s))
    log()
    log("## Seam joinery (case)")
    log()
    log(f"- The bridge walls are 3-4 mm thick, so the seam is thickened **on the inside only** with pads "
        f"(X {split_x - PAD_HALF_X:.0f}..{split_x + PAD_HALF_X:.0f}): front pad Y {FRONT_PAD['y']}, Z {floor_z:.0f}-{FRONT_PAD['z_top']:.0f}; "
        f"back pad Y {BACK_PAD['y']}, Z {floor_z:.0f}-{BACK_PAD['z_top']:.0f}. Wall at each peg is >= 12 mm thick.")
    log(f"- 2 pegs ({PEG_D} x {PEG_L} mm) on case_right at (Y, Z) {FRONT_PAD['peg_yz']} and {BACK_PAD['peg_yz']}; "
        f"holes {PEG_HOLE_D} x {PEG_HOLE_DEPTH} mm in case_left. Teardrop profile (45 deg point) so they print without support.")
    log(f"- 2 bolt laps under the bridge at " + ", ".join(f"({x:.1f}, {y:.1f})" for x, y in bolt_xy)
        + f": case_left owns a {SHELF_LOWER_T:.0f} mm lower slab, case_right a {SHELF_UPPER_T:.0f} mm upper slab, "
        f"each {2 * SHELF_HALF_X:.0f} x {FRONT_SHELF['depth']:.0f} mm and crossing the seam. "
        f"{BOLT_HOLE_D} mm through-hole; side-entry M3 nut slot ({NUT_AF + NUT_CLR} AF x {NUT_DEPTH} mm) inside the upper slab, open towards the inside of the bridge; "
        f"{LAP_Z_GAP} mm gap between the slabs (the bolt closes it); "
        f"the head sits in a {HEAD_CBORE_D} x {HEAD_CBORE_DEPTH} mm counterbore so the bottom stays flush for the plate. "
        f"**Bolt: M3 x 8 socket head.**")
    log()
    write_previews(parts)
    (OUT / "REPORT.md").write_text("\n".join(report) + "\n" + EXTRA_NOTES)
    print(f"\nwrote {OUT}")


EXTRA_NOTES = """
## Printing

- Print every part on its flat bottom (case: rim down; plate: underside down). Each fits the X2D bed, but give the
  case halves the whole bed. The STLs keep the assembled Z (the case starts at Z 3); Bambu Studio drops them to the bed.
- **Supports needed (case halves):** the underside of the key well, the roof of the bridge and the switch holders
  overhang the hollow shell. That was already true of the unmodified Cosmos case. Use tree supports with the Support
  For PLA interface. **case_right** also needs support under its upper bolt slabs (Z 9, 24 x 12 mm each). The pegs, peg holes,
  magnet pockets and nub holes print without support.
- **Plates:** no supports.
- **Holder:** print bottom-down as before, with the pegs pointing up; no supports.
- Bambu Studio projects (X2D, PLA on the left nozzle, Support For PLA on the right for interfaces only):
  `uv run tools/make_project.py projects/dactyl_keeb/out/case_left.stl --supports auto` (same for case_right);
  `uv run tools/make_project.py projects/dactyl_keeb/out/plate_left.stl` (same for plate_right and holder).
  CLI estimates at 0.20 mm (estimates only; slice and send from the GUI):

  | part | time | PLA | Support For PLA |
  |---|---|---|---|
  | case_left | 7 h 24 m | 149 g | 19 g |
  | case_right | 7 h 26 m | 150 g | 20 g |
  | plate_left | 1 h 12 m | 61 g | - |
  | plate_right | 0 h 41 m | 35 g | - |
  | holder | 0 h 8 m | 3 g | - |

## Assembly

1. Glue the magnets in with CA, case and plate in opposite polarity. Check each pair before the glue sets.
2. Glue the two plate pieces at the dovetails.
3. Slide an M3 nut into each nut slot in case_right's upper slabs (from inside the bridge, through the open bottom).
   The slots are closed above and below, so the nuts stay put when you turn the case over. Push the halves
   together (the pegs align them), then drive the M3 x 8 bolts up from below through case_left's counterbores.
   In the slicer, check that no support was generated inside the nut slots (5.9 mm bridges).
4. Push the nice!nano holder up into its bosses (pegs into the old insert holes).
5. Fit the plate: the nubs locate it, the magnets hold it, and it holds the holder in place.

## Couldn't do / open items

- **Holder retention:** the holder is held only by the plate. If it rattles (there is a 0.1 mm gap from the
  Cosmos export between holder and plate), add a dab of glue on one peg or a thin piece of tape under the holder.
- **Corner coverage:** the left half's back-outer corner is occupied by the nice!nano holder, so its nearest magnets are
  at (-93.9, 94.9) on the back wall and (-158.7, 9.6) on the side wall.
"""


def write_previews(parts):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    import trimesh
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    for name in parts:
        mesh = trimesh.load(OUT / f"{name}.stl", force="mesh")
        lo, hi = mesh.bounds
        ctr, span = (lo + hi) / 2, (hi - lo).max() / 2 * 1.02
        for view, elev, light in (("top", 90, (0.3, -0.4, 0.85)), ("bottom", -90, (0.3, -0.4, -0.85))):
            L = np.array(light) / np.linalg.norm(light)
            shade = 0.3 + 0.7 * np.clip(mesh.face_normals @ L, 0, 1)
            col = np.c_[0.15 * shade, 0.55 * shade, 0.9 * shade, np.ones_like(shade)]
            fig = plt.figure(figsize=(10, 10))
            ax = fig.add_subplot(projection="3d")
            ax.set_proj_type("ortho")
            ax.add_collection3d(Poly3DCollection(mesh.triangles, facecolors=col, edgecolor=(0, 0, 0, 0.05),
                                                 linewidths=0.1))
            for setlim, c in zip((ax.set_xlim, ax.set_ylim, ax.set_zlim), ctr):
                setlim(c - span, c + span)
            ax.set_box_aspect((1, 1, 1))
            ax.view_init(elev=elev, azim=-90)
            ax.set_xlabel("X"), ax.set_ylabel("Y")
            ax.set_title(f"{name} — {view} — {hi[0]-lo[0]:.1f} x {hi[1]-lo[1]:.1f} x {hi[2]-lo[2]:.1f} mm")
            fig.tight_layout()
            fig.savefig(PREV / f"{name}_{view}.png", dpi=90)
            plt.close(fig)


if __name__ == "__main__":
    main()
