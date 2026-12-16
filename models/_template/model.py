"""<Part name>: <what it's for>.

Run:  uv run models/<name>/model.py
Then: uv run tools/render.py models/<name>/out/<name>.stl
"""
import sys
from pathlib import Path

from build123d import *  # noqa: F403  (Box, Cylinder, Pos, Rot, fillet, chamfer, Align, ...)

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))  # repo/tools
from export import export  # noqa: E402  (cleaned STL + STEP + one-line summary)

# --- key dimensions (mm) ---
WIDTH = 40.0
DEPTH = 30.0
HEIGHT = 10.0
WALL = 2.0
CLEARANCE = 0.2

# --- geometry ---
part = Box(WIDTH, DEPTH, HEIGHT, align=(Align.CENTER, Align.CENTER, Align.MIN))
part -= Pos(0, 0, WALL) * Box(WIDTH - 2 * WALL, DEPTH - 2 * WALL, HEIGHT,
                              align=(Align.CENTER, Align.CENTER, Align.MIN))
part = chamfer(part.edges().group_by(Axis.Z)[0], 0.6)  # bottom edge chamfer (anti elephant-foot)

# --- export ---
export(part)  # -> out/<folder name>.stl + .step; for more parts: export(lid, "<name>_lid")
