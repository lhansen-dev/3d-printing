# Dactyl unibody

A 62-key, handwired, one-piece Dactyl-style keyboard, from a [Cosmos](https://ryanis.cool/cosmos/) export to a working
ZMK board. The original case is too wide for a 256 mm bed and expects heat-set inserts. `mods.py` makes it printable
and screwless without touching the key positions or the top surface:

- **Case split at the centre bridge** into two halves, joined by alignment pegs and glued overlapping slabs.
- **Bottom plate split 45 mm away** from the case seam and joined by glued dovetails, so it braces the case seam.
- **10 pairs of 5 × 2 mm magnets** hold the plate on, in place of the 14 screw bosses. **7 nubs** keep it from sliding.
- **A new controller holder** for a SuperMini nRF52840 (nice!nano pinout), pegged into the case.
- **Wrist rests** (`wrist_rest/`) that nest against the case.

Everything is checked before export: one valid solid per part, each part fits the bed, no part collides with another,
magnet pockets line up, and the key area is unchanged. The results are in `out/REPORT.md`.

## Build it

Open the **[assembly guide](https://lhansen-dev.github.io/3d-printing/projects/dactyl_keeb/assembly-guide.html)** (source: `assembly-guide.html`). It covers:

1. The parts and hardware list
2. Gluing the plate, the magnets (with polarity) and the case
3. Wiring the 6 × 12 matrix, using a true-scale wiring map you can filter by wire, plus a cut list
4. The controller pinout and the ZMK firmware
5. A keymap cheatsheet for blank keycaps, and troubleshooting

Read `STATUS.md` before you print: it records what was printed, what went wrong and what to do differently. In short:
use **0.15 mm per side** clearance for the holder pegs, check that "bare" copper row wire really is bare, and expect
support in the case's magnet pockets unless you block it.

## Regenerate the parts

From the repo root, with the setup in the [main README](../../README.md):

```sh
uv run projects/dactyl_keeb/mods.py               # case, plate and holder -> out/ (STEP + STL) and out/REPORT.md
uv run projects/dactyl_keeb/wiring.py             # wiring plan -> assembly-guide.html
uv run projects/dactyl_keeb/wrist_rest/model.py   # wrist rests -> wrist_rest/out/
uv run tools/make_project.py projects/dactyl_keeb/out/case_left.stl --supports auto   # same for case_right
uv run tools/make_project.py projects/dactyl_keeb/out/plate_left.stl                  # same for plate_right, holder
```

The keycaps were printed from third-party 1u STEPs that aren't in this repo. Put your own in this folder (62 blank,
printed upside down, and 2 homing).

## Firmware

`zmk/` is a ZMK v0.3 shield (`dactyl_unibody`) for the `nice_nano_v2` board, USB only, with ZMK Studio enabled.

```sh
sh projects/dactyl_keeb/zmk/build.sh    # needs Docker (e.g. `colima start`); writes out/dactyl_unibody.uf2
```

Double-tap RST (or press **fn + tab**) and copy the `.uf2` onto the drive that appears. [`zmk/keytest.html`](https://lhansen-dev.github.io/3d-printing/projects/dactyl_keeb/zmk/keytest.html) is a key
tester page. Remap keys live at [zmk.studio](https://zmk.studio) after unlocking with **fn + \\**.

On this build's SuperMini, P0.10 is dead, so column 11 is wired to P1.01. If your controller is fine, you can use the
guide's pinout as it is and change that one line in `dactyl_unibody.overlay`.

## Files

| File | What it is |
|---|---|
| `cosmotylunibody.step` | The Cosmos export, untouched; `cosmos_expert_mode_export.json` is its Cosmos settings |
| `dactyl-cad-mods.md` | The spec `mods.py` implements |
| `mods.py` | Turns the export into printable parts |
| `wiring.py` | Plans the matrix wiring from the CAD and writes it into the guide |
| `assembly-guide.html` | The build manual |
| `zmk/` | Firmware shield, keymap, build script, layout generator and key tester |
| `wrist_rest/model.py` | Wrist rests |
| `STATUS.md` | Build log and lessons |
