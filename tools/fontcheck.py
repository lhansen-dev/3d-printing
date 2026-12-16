"""Compare fonts for printed text: size, pieces and how much of each glyph is a hairline.

    uv run tools/fontcheck.py "Maia" --height 13                  # default script candidates
    uv run tools/fontcheck.py "MAIA" --height 8 --font "Avenir Next" --font "/path/X.ttf"
    uv run tools/fontcheck.py "Maia" --png out/fonts.png          # true-scale preview, thin in red

"thin" is the area of strokes narrower than --min-width (default 0.8 mm = 2 lines on a 0.4
nozzle), found by opening the outline by that width. Under ~5% (tapered tips) prints fine as a
first-layer inlay; 13%+ loses visible parts of letters. A font name OCCT can't find silently
falls back to Arial: rows that render identical to Arial are marked FALLBACK. Pass the .ttf
path instead (macOS: /System/Library/Fonts/Supplemental/).
"""
import argparse
import sys
from pathlib import Path

import numpy as np
from shapely import affinity
from shapely.geometry import Polygon
from shapely.ops import unary_union

SUPP = "/System/Library/Fonts/Supplemental/"
SCRIPT_FONTS = [SUPP + "Brush Script.ttf", "Snell Roundhand", SUPP + "Apple Chancery.ttf",
                SUPP + "Bradley Hand Bold.ttf", SUPP + "Zapfino.ttf"]


def outline(text, font, bold=False):
    """Text outline as a shapely geometry (font size 20, unscaled)."""
    from build123d import Align, FontStyle, Text
    kw = {"font_path": font} if font.endswith((".ttf", ".otf", ".ttc")) else {"font": font}
    if bold:
        kw["font_style"] = FontStyle.BOLD
    sk = Text(text, font_size=20, align=(Align.CENTER, Align.CENTER), **kw)

    def ring(w):
        pts = []
        for e in w.edges():
            n = max(4, int(e.length / 0.05))
            pts += [(v.X, v.Y) for v in (e.position_at(t) for t in np.linspace(0, 1, n, endpoint=False))]
        return pts

    return unary_union([Polygon(ring(f.outer_wire()), [ring(w) for w in f.inner_wires()]).buffer(0)
                        for f in sk.faces()])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("text")
    ap.add_argument("--height", type=float, default=10.0, help="overall text height, mm")
    ap.add_argument("--font", action="append", help="font name or .ttf path (repeatable); "
                    "default: macOS script fonts")
    ap.add_argument("--bold", action="store_true")
    ap.add_argument("--min-width", type=float, default=0.8, help="thinnest printable stroke, mm")
    ap.add_argument("--png", type=Path, help="write a true-scale preview")
    a = ap.parse_args()

    fonts = a.font or SCRIPT_FONTS
    arial = outline(a.text, "Arial", a.bold)
    rows = []
    for f in fonts:
        try:
            g = outline(a.text, f, a.bold)
        except Exception as e:  # noqa: BLE001
            print(f"{Path(f).stem:24} FAILED: {e}")
            continue
        fallback = Path(f).suffix == "" and abs(g.area - arial.area) < 1e-6 and g.bounds == arial.bounds
        x0, y0, x1, y1 = g.bounds
        g = affinity.scale(g, a.height / (y1 - y0), a.height / (y1 - y0), origin=(0, 0))
        x0, y0, x1, y1 = g.bounds
        thin = g.difference(g.buffer(-a.min_width / 2).buffer(a.min_width / 2))
        pieces = len(getattr(g, "geoms", [g]))
        pct = 100 * thin.area / g.area
        name = Path(f).stem
        print(f"{name:24} {x1 - x0:6.1f} x {y1 - y0:5.1f} mm  pieces {pieces:2}  "
              f"thin<{a.min_width}: {pct:4.0f}%" + ("  FALLBACK (font not found, this is Arial)" if fallback else ""))
        rows.append((name, g, thin, pct, fallback))

    if a.png and rows:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        w = max(r[1].bounds[2] - r[1].bounds[0] for r in rows) / 2 + 2
        fig, axes = plt.subplots(len(rows), 1, figsize=(8, 2.2 * len(rows)), squeeze=False)
        for ax, (name, g, thin, pct, fb) in zip(axes[:, 0], rows):
            for geom, col in ((g, "#2a6fdb"), (thin, "#e8481c")):
                for p in getattr(geom, "geoms", [geom]):
                    if p.is_empty or p.geom_type != "Polygon":
                        continue
                    ax.fill(*p.exterior.xy, color=col, lw=0)
                    for h in p.interiors:
                        ax.fill(*h.xy, color="white", lw=0)
            ax.set_title(f"{name}: {pct:.0f}% thinner than {a.min_width} mm" + (" (FALLBACK)" if fb else ""),
                         fontsize=9)
            ax.set_aspect("equal")
            ax.set_xlim(-w, w)
            ax.set_ylim(-a.height * 0.75, a.height * 0.75)
            ax.tick_params(labelsize=6)
        fig.tight_layout()
        fig.savefig(a.png, dpi=110)
        print(a.png)


if __name__ == "__main__":
    sys.exit(main())
