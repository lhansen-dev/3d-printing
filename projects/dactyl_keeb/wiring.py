"""Wiring plan for the Dactyl unibody, drawn into assembly-guide.html.

Reads the switch holders from the Cosmos STEP (via mods.load) and the key definitions from
cosmos_expert_mode_export.json, matches each switch to its key, assigns the 6 x 12 matrix (thumb keys go
to the free R4/R5 slot whose column is nearest), routes every row and column wire through the real 3D pin
positions, and writes keys, wires, cut lengths and controller pins into the guide's `const WIRE=...;` line.

    uv run projects/dactyl_keeb/wiring.py
"""
import sys, re, json, math, itertools
from pathlib import Path
import numpy as np
from scipy.optimize import linear_sum_assignment
from build123d import GeomType

HERE = Path(__file__).resolve().parent
GUIDE = HERE / "assembly-guide.html"
sys.path.insert(0, str(HERE))
import mods

# ---- switch holders: centre, plate normal, side faces ----
P = mods.load()

hs = []
for s in P["Switch_Holders"].solids():
    c = s.center()
    faces = [f for f in s.faces() if f.geom_type == GeomType.PLANE]
    # key normal: normal of the largest planar face
    big = max(faces, key=lambda f: f.area)
    n = np.array(tuple(big.normal_at()))
    if n[2] < 0: n = -n
    # side faces (normal perpendicular to n), weighted direction mod 90 deg
    sides = []
    for f in faces:
        m = np.array(tuple(f.normal_at()))
        if abs(m @ n) < 0.05:
            sides.append((f.area, m))
    bb = s.bounding_box()
    hs.append(dict(c=[c.X, c.Y, c.Z], n=n.tolist(), sides=[(a, m.tolist()) for a, m in sides],
                    bb=[bb.min.X, bb.min.Y, bb.min.Z, bb.max.X, bb.max.Y, bb.max.Z]))

# ---- keys from the Cosmos export, matched to holders ----
src = (HERE / "cosmos_expert_mode_export.json").read_text()
def R(axis, deg, origin=(0,0,0)):
    a = math.radians(deg); u = np.array(axis, float); u /= np.linalg.norm(u)
    K = np.array([[0,-u[2],u[1]],[u[2],0,-u[0]],[-u[1],u[0],0]])
    Rm = np.eye(3) + math.sin(a)*K + (1-math.cos(a))*K@K
    M = np.eye(4); M[:3,:3] = Rm; o = np.array(origin, float); M[:3,3] = o - Rm@o
    return M
def T(x,y,z): M=np.eye(4); M[:3,3]=[x,y,z]; return M
num = r"(-?[\d.]+)"
def parse_chain(txt, planes):
    M = np.eye(4)
    i = 0
    toks = re.finditer(r"\.(rotate|translate|placeRow|placeColumn|placeOnMatrix|transformBy)\(", txt)
    pos = 0
    for m in toks:
        if m.start() < pos: continue
        name = m.group(1); j = m.end(); depth = 1
        while depth:
            depth += {'(':1,')':-1}.get(txt[j],0); j += 1
        arg = txt[m.end():j-1]; pos = j
        if name == "rotate":
            v = [float(x) for x in re.findall(num, arg)]
            M = R(v[4:7], v[0], v[1:4]) @ M
        elif name == "translate":
            v = [float(x) for x in re.findall(num, arg)[:3]]; M = T(*v) @ M
        elif name in ("placeRow","placeColumn","placeOnMatrix"):
            d = dict((k, float(v)) for k, v in re.findall(r"(\w+):\s*"+num, arg))
            if name == "placeOnMatrix":
                M = T(d["column"]*d["spacingOfColumns"], -d["row"]*d["spacingOfRows"], 0) @ M
            elif name == "placeRow":
                c = d["curvatureOfColumn"]; s = d["spacingOfRows"]
                if c: r = s/2/math.tan(math.radians(c)/2); M = R((1,0,0), -d["row"]*c, (0,0,r)) @ M
                else: M = T(0, -d["row"]*s, 0) @ M
            else:
                c = d["curvatureOfRow"]; s = d["spacingOfColumns"]
                if c: r = s/2/math.tan(math.radians(c)/2); M = R((0,1,0), -d["column"]*c, (0,0,r)) @ M
                else: M = T(d["column"]*s, 0, 0) @ M
        elif name == "transformBy":
            a = arg.strip()
            if a in planes: M = planes[a] @ M
            else: M = parse_chain(a, planes) @ M
    return M
planes = {}
for name in ["rightFingersPlane","rightThumbsPlane","leftFingersPlane","leftThumbsPlane"]:
    m = re.search(r"const "+name+r" = new Trsf\(\)(.*?)\n\n", src, re.S)
    planes[name] = parse_chain(m.group(1), planes)
keys = []
for blk in re.split(r"\n  \{\n", src.split("/** Definitions for all keys. */")[1])[1:]:
    pos = re.search(r"position: new Trsf\(\)(.*?)keycap:", blk, re.S).group(1)
    letter = re.search(r'letter: "((?:[^"\\]|\\.)*)"', blk).group(1).strip().replace('\\\\','\\')
    side = "L" if "leftFingers" in pos or "leftThumbs" in pos else "R"
    cl = "thumb" if "Thumbs" in pos else "finger"
    M = parse_chain(pos, planes)
    keys.append(dict(letter=letter, side=side, cluster=cl, M=M.tolist()))
from scipy.optimize import linear_sum_assignment
A = np.array([[np.linalg.norm(np.array(k["M"])[:2,3] - np.array(h["c"][:2])) for h in hs] for k in keys])
ri, ci = linear_sum_assignment(A)
d = A[ri, ci]
print("match dist mean %.1f max %.1f" % (d.mean(), d.max()))
for k, j in zip(ri, ci): keys[k]["h"] = int(j)
for k in sorted(keys, key=lambda k: -A[keys.index(k), k["h"]])[:5]:
    print(k["letter"], k["side"], np.round(np.array(k["M"])[:3,3],1), np.round(hs[k["h"]]["c"],1))

# ---- matrix, geometry, nets ----
COLS = {  # finger keys per column, from the guide's matrix (rows R0..R4)
 0:['`','tab','caps','shift'], 1:['1','q','a','z'], 2:['2','w','s','x','<-'], 3:['3','e','d','c','->'],
 4:['4','r','f','v'], 5:['5','t','g','b'],
 6:['6','y','h','n'], 7:['7','u','j','m'], 8:['8','i','k',',','['], 9:['9','o','l','.',']'],
 10:['0','p',';','/'], 11:['-','=','\\','shft']}
NAME = {'<-':'←','->':'→','shft':'shift','\\':'\\'}
for k in keys:
    if k["letter"] == '\\"': k["letter"] = "\\"
    h = hs[k["h"]]; M = np.array(k["M"])
    n = np.array(h["n"]); c = np.array(h["c"])
    # in-plane axes from holder side faces, matched to the model's north
    ey_m = M[:3,1] - (M[:3,1]@n)*n; ey_m /= np.linalg.norm(ey_m)
    side = max(h["sides"], key=lambda s: s[0])[1]; s1 = np.array(side); s1 -= (s1@n)*n; s1 /= np.linalg.norm(s1)
    s2 = np.cross(n, s1)
    ey = max([s1, -s1, s2, -s2], key=lambda v: v@ey_m)
    ex = np.cross(ey, n)
    k.update(n=n, c=c, ex=ex, ey=ey)
    for col, ls in COLS.items():
        if k["cluster"] == "finger" and k["letter"] in ls and (col < 6) == (k["side"] == "L"):
            k["col"], k["row"] = col, ls.index(k["letter"])
# thumbs: free matrix slots on their side (R5 anywhere, R4 where no arrow/bracket key is), chosen so
# the longest jumper from a thumb key to its column's lowest finger key is as short as possible
for side, cols in (("L", list(range(0, 6))), ("R", list(range(6, 12)))):
    th = [k for k in keys if k["cluster"] == "thumb" and k["side"] == side]
    used = {(k["row"], k["col"]) for k in keys if "col" in k}
    slots = [(r, c) for r in (4, 5) for c in cols if (r, c) not in used]
    low = {c: min((k for k in keys if k.get("col") == c), key=lambda k: k["c"][1])["c"][:2] for c in cols}
    A = np.array([[np.linalg.norm(t["c"][:2] - low[c]) for r, c in slots] for t in th])
    best = min(itertools.permutations(range(len(slots)), len(th)),
               key=lambda pm: (round(max(A[i, j] for i, j in enumerate(pm))), sum(A[i, j] for i, j in enumerate(pm))))
    for i, j in enumerate(best):
        th[i]["row"], th[i]["col"] = slots[j]
        print(side, th[i]["letter"], "-> R%dC%d" % slots[j], "jumper %.0f mm" % A[i, j])
# 2026-12-13 (user): R4's row wire was soldered through spc (L) and entr (R) too, and the user prefers it. Their
# planned columns (C4, C7) already hold the alts on R4, so they move to R4's free columns nearest them.
for letter, side, col in (("spc", "L", 1), ("entr", "R", 10)):
    t = next(k for k in keys if k["cluster"] == "thumb" and k["letter"] == letter and k["side"] == side)
    t["row"], t["col"] = 4, col
    print(side, letter, "-> R4C%d (override)" % col)
print([ (k["letter"],k["side"]) for k in keys if "col" not in k]); assert len({(k["row"], k["col"]) for k in keys}) == 62
def P(p): return [round(float(p[0]), 2), round(float(p[1]), 2)]
DROP = 6.0   # pins sit ~6 mm below the holder centre along -n
# Row wires cross each switch's south half, 2.5 mm in from its south edge (user's idea, 2026-12-08: the top row has
# no room north of the switches). The diode runs south from pin B beside the centre post; its banded leg meets the
# row at (pin B x, ROW_Y). The column crosses the row on the switch, ~7 mm from pin A, so sleeves clear the iron.
ROW_Y = -4.5
out = []
for k in keys:
    c, ex, ey, n = k["c"], k["ex"], k["ey"], k["n"]
    loc = lambda x, y, d=0: c + x*ex + y*ey - d*n
    out.append(dict(l=NAME.get(k["letter"], k["letter"]), s=k["side"], r=k["row"], c=k["col"], t=k["cluster"] == "thumb",
        o=P(c), q=[P(loc(x, y, 3)) for x, y in ((-7,-7),(7,-7),(7,7),(-7,7))],
        a=P(loc(-3.81, 2.54, DROP)), b=P(loc(2.54, 5.08, DROP)), w=P(loc(2.54, ROW_Y, DROP)), stem=P(loc(0, 0, DROP))))

# ---------------- nets ----------------
for k in keys:
    k["s"], k["l"], k["t"] = k["side"], NAME.get(k["letter"], k["letter"]), k["cluster"] == "thumb"
for k in keys:
    c, ex, ey, n = k["c"], k["ex"], k["ey"], k["n"]
    k["A3"] = c - 3.81*ex + 2.54*ey - DROP*n
    k["B3"] = c + 2.54*ex + 5.08*ey - DROP*n
    k["W3"] = c + 2.54*ex + ROW_Y*ey - DROP*n   # where the diode's banded leg meets the row wire
NRF = {0:'0.08',1:'0.06',2:'0.17',3:'0.20',4:'0.22',5:'0.24',6:'1.00',7:'0.11',8:'1.04',9:'1.06',10:'0.09',14:'1.11',15:'1.13',16:'0.10',18:'1.15',19:'0.02',20:'0.29',21:'0.31'}
# The SuperMini nRF52840 (user's photo, 2026-12-05): 13 holes per side, socket side up, USB at the top. The extra
# top row is B- / B+; below it the usual Pro Micro 12, printed as port names (031 = P0.31). Holes are ~1.0 mm from
# both board ends; the board (32.6 mm long) sits against the holder's front wall at Y 49.06.
LEFT = ['B-', '006', '008', 'GND', 'GND', '017', '020', '022', '024', '100', '011', '104', '106']
RIGHT = ['B+', 'RAW', 'GND', 'RST', 'VCC', '031', '029', '002', '115', '113', '111', '010', '009']
SILK = {d: v.replace('.', '') for d, v in NRF.items()}             # D number -> printed name
DOF = {v: d for d, v in SILK.items()}                             # printed name -> D number
RP, CP = [21,20,19,18,15,14], [1,0,2,3,4,5,6,7,8,9,10,16]
NETOF = {SILK[p]: f"R{i}" for i, p in enumerate(RP)} | {SILK[p]: f"C{i}" for i, p in enumerate(CP)}
BOARD_Z = 7.5
PIN_Y0 = 49.06 + 1.0 + 12 * 2.54     # top row (B-/B+), nearest the USB end
pins = []
for col, x, names in (("L", -148.06, LEFT), ("R", -132.69, RIGHT)):
    for i, nm in enumerate(names):
        d = DOF.get(nm)
        pins.append(dict(side=col, i=i, name=nm, d=d, p=NRF.get(d, ""), net=NETOF.get(nm, ""), x=x, y=round(PIN_Y0 - 2.54*i, 2)))
BRIDGE = (12.0, 20.0)   # half-width of the bridge passage (x) and wire height there
def L(pts): return sum(np.linalg.norm(np.array(b) - np.array(a)) for a, b in zip(pts, pts[1:]))
def best_path(nodes, key):
    if len(nodes) <= 1: return list(nodes)
    return list(min(itertools.permutations(nodes), key=lambda pm: L([key(k) for k in pm])))
nets = []
for kind, idx in [("R", i) for i in range(6)] + [("C", i) for i in range(12)]:
    nid = f"{kind}{idx}"
    pin = next(p for p in pins if p["net"] == nid)
    pin3 = np.array([pin["x"], pin["y"], BOARD_Z])
    ks = [k for k in keys if (k["row"] if kind == "R" else k["col"]) == idx]
    att = "W3" if kind == "R" else "A3"
    get = lambda k: k[att]
    segs = []   # (pts3d list, jumper?)
    order = []
    if kind == "C":
        order = best_path(ks, get)
        if np.linalg.norm(get(order[-1]) - pin3) < np.linalg.norm(get(order[0]) - pin3): order = order[::-1]
        for a, b in zip(order, order[1:]):
            segs.append(([get(a), get(b)], np.linalg.norm(get(a) - get(b)) > 30))
    else:
        sides = [best_path([k for k in ks if k["s"] == s], get) for s in "LR"]
        sides = [s for s in sides if s]
        if len(sides) == 2:
            l, r = min(((l, r) for l in (sides[0], sides[0][::-1]) for r in (sides[1], sides[1][::-1])),
                       key=lambda lr: np.linalg.norm(get(lr[0][-1]) - get(lr[1][0])))
        else:
            l, r = sides[0], []
        order = l + r
        for seq in (l, r):
            for a, b in zip(seq, seq[1:]):
                d = np.linalg.norm(get(a) - get(b))
                segs.append(([get(a), get(b)], d > 30))
        if r:
            a, b = get(l[-1]), get(r[0])
            segs.append(([a, np.array([-BRIDGE[0], 20 - 2.2*idx, BRIDGE[1]]), np.array([BRIDGE[0], 20 - 2.2*idx, BRIDGE[1]]), b], True))
    # run to the controller from the closest key on the net
    def runpts(k):
        r = [get(k)]
        if k["s"] == "R":
            r += [np.array([BRIDGE[0], 30 - 2.2*idx, BRIDGE[1]]), np.array([-BRIDGE[0], 30 - 2.2*idx, BRIDGE[1]])]
        return r + [pin3]
    near = min(order, key=lambda k: L(runpts(k)))
    run = runpts(near)
    run_mm = int(math.ceil((L(run) * 1.25 + 40) / 10) * 10)
    up10 = lambda v: int(math.ceil(v / 10) * 10)
    # Rows: bare copper along the keys, red 28 AWG links over the long hops (j, > 30 mm), +15 mm per link to
    # solder. Columns (changed 2026-12-13, user: rows done in bare copper, columns in stranded): one piece of black
    # 28 AWG stranded per column, hops included, stripped in a short window at each pin A, so no sleeves.
    if kind == "R":
        hop_mm = up10(sum(L(p) * 1.15 + 15 for p, j in segs if j))
        bare_mm = up10(sum(L(p) for p, j in segs if not j) * 1.15 + 20)
        strand_mm = 0
    else:
        hop_mm = bare_mm = 0
        strand_mm = up10(sum(L(p) for p, j in segs) * 1.15 + 30)
    wire_mm = bare_mm + hop_mm + strand_mm
    sleeves = 0
    nets.append(dict(id=nid, kind=kind, i=idx, pin=pin["name"], d=pin["d"], p=pin["p"],
        keys=[f'{k["l"]}' + (" (L)" if k["s"] == "L" else " (R)") for k in order],
        segs=[dict(pts=[P(q) for q in p], j=bool(j)) for p, j in segs],
        run=dict(pts=[P(q) for q in run], mm=run_mm, frm=near["l"] + (" (L)" if near["s"] == "L" else " (R)")),
        wire=wire_mm, bare=bare_mm, hop=hop_mm, strand=strand_mm, sleeves=sleeves))
    print(nid, pin["name"], "keys", len(order), "run", run_mm, "from", near["l"], near["s"], "wire", wire_mm)
data = json.dumps(dict(keys=out, nets=nets, pins=pins), separators=(",", ":"), ensure_ascii=False)
html = GUIDE.read_text()
new, n = re.subn(r"^const WIRE=.*;$", lambda m: "const WIRE=" + data + ";", html, count=1, flags=re.M)
assert n == 1, "const WIRE=...; line not found in the guide"
GUIDE.write_text(new)
print(f"wrote wiring data into {GUIDE.name}: {len(out)} keys, {len(nets)} wires, "
      f"{sum(n['wire'] for n in nets)/1000:.1f} m along the keys, {sum(n['run']['mm'] for n in nets)/1000:.1f} m stranded")
