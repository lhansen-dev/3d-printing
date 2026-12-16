"""Calibration/test part: a post with a flat 90-degree overhang shelf (needs support)."""
from pathlib import Path
from build123d import Align, Box, Pos, export_stl
C, MIN = Align.CENTER, Align.MIN

post = Box(15, 15, 20, align=(C, C, MIN))
shelf = Pos(10, 0, 20) * Box(35, 15, 4, align=(C, C, MIN))
part = post + shelf

out = Path(__file__).parent / "out"
out.mkdir(exist_ok=True)
export_stl(part, str(out / "test_overhang.stl"))
print("bbox:", part.bounding_box())
