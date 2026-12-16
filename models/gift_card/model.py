"""Gift card: credit-card sized PLA card with raised two-colour branding + gift code.

Base card in one PLA colour, raised logo/text in a second PLA colour. Because the
text sits entirely above the base, there is exactly ONE filament swap per print.

Run:  uv run models/gift_card/model.py
Out:  out/gift_card_base.stl, out/gift_card_text.stl (same coordinate frame),
      out/gift_card.stl (combined, for rendering)
"""
import math
from pathlib import Path

from build123d import *  # noqa: F403

# --- key dimensions (mm) ---
CARD_W, CARD_H = 85.6, 53.98     # ISO/IEC 7810 ID-1 (credit card)
CARD_R = 3.18                    # ID-1 corner radius
CARD_T = 1.2                     # base thickness (real cards are 0.76; PLA needs a bit more)
RAISE = 0.6                      # raised text/logo height (3 layers @ 0.2)
BOTTOM_CHAMFER = 0.4

CODE = "XXXXXXXXXXXX"            # placeholder: put the real gift card code here (12 chars fit)
BRAND_A, BRAND_B = "your", "business"   # placeholder: the business name, split where the font changes
FONT = "Avenir Next"
MONO = "Menlo"

LOGO_R = 7.5                     # hexagon circumradius
LOGO_STROKE = 0.8                # line width (2 extrusion lines); original is hairline
WORD_SIZE = 8.6                  # wordmark font size
LABEL_SIZE = 5.0
CODE_SIZE = 7.5
MESSAGE = "Thank you, friend"     # placeholder; followed by a drawn heart (fonts can't extrude emoji)
MESSAGE_SIZE = 5.0
HEART_W = 4.2
MARGIN = 6.0

# --- logo: pointy-top hexagon (cube outline) + inscribed circle ---
# Measured off the supplied logo: circle r = 0.64 * hex circumradius. Upper-left,
# upper-right and bottom vertices run to the centre; top, lower-left, lower-right
# stop at the circle.
def logo(r: float, w: float) -> Sketch:
    verts = [(r * math.cos(math.radians(90 + 60 * i)), r * math.sin(math.radians(90 + 60 * i)))
             for i in range(6)]  # 0=top,1=upper-left,2=lower-left,3=bottom,4=lower-right,5=upper-right
    rc = 0.64 * r
    s = RegularPolygon(r + w / 2, 6, major_radius=True, rotation=30) \
        - RegularPolygon(r - w / 2, 6, major_radius=True, rotation=30)
    s += Circle(rc + w / 2) - Circle(rc - w / 2)
    for i, (x, y) in enumerate(verts):
        if i in (1, 3, 5):
            a, b = (0, 0), (x, y)
        else:
            k = rc / r
            a, b = (x * k, y * k), (x, y)
        L = math.dist(a, b)
        ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        s += Pos((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) * Rot(0, 0, ang) * Rectangle(L, w)
    return s


def text(t, size, font, style=FontStyle.REGULAR, **kw) -> Sketch:
    return Text(t, size, font=font, font_style=style, align=(Align.MIN, Align.CENTER), **kw)


# --- layout (origin = card centre) ---
mark = logo(LOGO_R, LOGO_STROKE)
wa = text(BRAND_A, WORD_SIZE, FONT, FontStyle.BOLD)
wb = text(BRAND_B, WORD_SIZE, FONT)
gap_logo, gap_word = 3.0, 1.6
wa_w, wb_w = wa.bounding_box().size.X, wb.bounding_box().size.X
row_w = 2 * LOGO_R * math.cos(math.radians(30)) + gap_logo + wa_w + gap_word + wb_w
x0 = -row_w / 2
row_y = CARD_H / 2 - MARGIN - LOGO_R
hex_half_w = LOGO_R * math.cos(math.radians(30))
x_text = x0 + 2 * hex_half_w + gap_logo
bb_a = wa.bounding_box()
dy = row_y - (bb_a.min.Y + bb_a.max.Y) / 2  # centre "circle" on the logo
art = Pos(x0 + hex_half_w, row_y) * mark
art += Pos(x_text - wa.bounding_box().min.X, dy) * wa
art += Pos(x_text + wa_w + gap_word - wb.bounding_box().min.X, dy) * wb

def heart(w: float) -> Sketch:
    """Heart from a 45-degree square plus two lobes; w = overall width."""
    a = w / (1 + 1 / math.sqrt(2))  # square side: w = a/sqrt2 + a
    r = a / 2
    sq = Rot(0, 0, 45) * Rectangle(a, a)
    d = a / math.sqrt(2) / 2   # lobe centres sit on the two upper edges' midpoints
    return sq + Pos(-d, d) * Circle(r) + Pos(d, d) * Circle(r)


label = Text("GIFT CARD", LABEL_SIZE, font=FONT, font_style=FontStyle.BOLD)
code = Text(CODE, CODE_SIZE, font=MONO, font_style=FontStyle.BOLD)
art += Pos(0, 1.5) * label
art += Pos(0, -9.0) * code

# bottom line: message + heart, centred as a group on the text's cap height
msg = text(MESSAGE, MESSAGE_SIZE, FONT, FontStyle.BOLD)
hrt = heart(HEART_W)
mb, hb = msg.bounding_box(), hrt.bounding_box()
gap_h = 1.4
line_w = mb.size.X + gap_h + hb.size.X
msg_y = -CARD_H / 2 + MARGIN + 1.5
mx = -line_w / 2 - mb.min.X
art += Pos(mx, msg_y) * msg
cap = msg_y + mb.max.Y   # top of the capitals ("T", "J", "h")
base_y = cap - 0.7 * MESSAGE_SIZE   # approx baseline
art += Pos(-line_w / 2 + mb.size.X + gap_h - hb.min.X, (cap + base_y) / 2 - (hb.min.Y + hb.max.Y) / 2) * hrt

# --- solids ---
base = extrude(RectangleRounded(CARD_W, CARD_H, CARD_R), CARD_T)
base = chamfer(base.edges().group_by(Axis.Z)[0], BOTTOM_CHAMFER)
raised = Pos(0, 0, CARD_T) * extrude(art, RAISE)

ab = art.bounding_box()
assert ab.size.X < CARD_W - 2 * 3 and ab.size.Y < CARD_H - 2 * 3, f"art too big: {ab.size}"

# --- export (centre the card on a positive-coordinate frame so both STLs share it) ---
name = Path(__file__).parent.name
out = Path(__file__).parent / "out"
out.mkdir(exist_ok=True)
export_stl(base, str(out / f"{name}_base.stl"))
export_stl(raised, str(out / f"{name}_text.stl"))
export_stl(Compound([base, raised]), str(out / f"{name}.stl"))
export_step(Compound([base, raised]), str(out / f"{name}.step"))
print(f"{name}: card {CARD_W} x {CARD_H} x {CARD_T + RAISE} mm, art {ab.size.X:.1f} x {ab.size.Y:.1f} mm")
print(f"  wordmark row width {row_w:.1f} mm, code width {code.bounding_box().size.X:.1f} mm")
