# Dactyl Unibody — CAD Mods for Printing (Split + Magnets)

## Context

I designed a unibody Dactyl-style keyboard in the Cosmos keyboard generator (ryanis.cool/cosmos) and exported the case and bottom plate as STEP files. They are in this folder. Modify them so they can be printed on my printer and assembled without heat-set inserts.

- **Printer:** Bambu Lab X2D. Build volume 256 × 256 × 260 mm (dual-nozzle area: 235.5 × 256 × 256 mm).
- **Board:** about 310–355 mm wide, so it must be split into two pieces.
- **Controller:** one nice!nano (nRF52840) in the generator's holder, with a USB cutout that the generator placed automatically on or near the centre bridge.
- **Switches:** MX, handwired. 62 keys.
- **Fasteners in the export:** 14 auto-placed screw bosses sized for M3 heat-set inserts. I am **not** using inserts.

## Tooling

- Use **build123d** (preferred) or **CadQuery** in Python. Install with pip if missing.
- Load the STEP files, modify them, and export:
  - **STEP** for every output part, so I can make further edits.
  - **3MF or STL** for every output part, for printing.
- Put all outputs in `./out/`. Keep the original STEP files untouched.
- Write a single script, `mods.py`, that regenerates every output from the originals. Put all dimensions in named constants at the top.

## Task 1 — Split the case at the centre bridge

1. Cut the case with a vertical plane at **x = 0**, the centre of the bridge between the two key clusters.
2. **Check the USB cutout and nice!nano holder first.** If the cut plane passes through either of them, or within 5 mm of them, move the cut 10–15 mm sideways, away from them. Report the final cut position.
3. Each half must fit within **250 × 250 mm** in XY, leaving a margin on the 256 mm bed. If it doesn't, report the halves' bounding boxes and stop.
4. Add joinery on the seam faces:
   - **2 alignment pegs:** 4 mm diameter, 6 mm long, on one half. On the other half, matching holes 4.3 mm in diameter and 6.5 mm deep. Place them where the wall is at least 8 mm thick.
   - **2 bolt tabs under the bridge:** a tab on each half that overlaps the seam, with a through-hole for an **M3 bolt (3.4 mm hole)** and a **hex nut trap** (M3 nut, 5.7 mm across flats + 0.2 mm clearance, 2.6 mm deep). Tabs at least 4 mm thick. They must not block the bottom plate from sitting flush.
   - If the bridge is too thin for the tabs, thicken it locally on the underside only. **Never change the top surface or the key positions.**

## Task 2 — Replace the screw bosses with magnet pockets

Magnets are neodymium discs, **2 mm thick**. I have several diameters:

| Magnet | Pocket diameter | Minimum boss outside diameter |
|---|---|---|
| **5 × 2 mm (default)** | **5.25 mm** | **7.5 mm** |
| 4 × 2 mm (fallback) | 4.25 mm | 6.5 mm |

**Choosing the size:** measure the outside diameters of the existing bosses. Use **5 × 2 mm** unless more than a third of the chosen bosses would need thickening to reach 7.5 mm; in that case, use **4 × 2 mm** everywhere. Use one size throughout, and report which size you used and why.

1. Find the 14 screw-insert bosses in the case and the matching holes in the bottom plate.
2. Pick the boss locations: **8–10** for 5 × 2 mm magnets, or **10–12** for 4 × 2 mm. Spread them evenly around the perimeter, with at least one near each corner of each half. Leave the remaining bosses as plain holes or fill them; tell me which you did.
3. At each chosen location:
   - **Case boss:** remove the insert hole and cut a pocket of the **pocket diameter × 2.1 mm deep**, opening at the boss's bottom face.
   - **Plate:** cut a matching pocket of the **pocket diameter × 2.1 mm**, opening at the plate's top face, exactly opposite the case pocket.
4. **Boss wall check:** the boss's outside diameter must be at least the **minimum boss outside diameter** from the table, so that there is at least 1.1 mm of plastic around the pocket. Thicken any boss that is smaller.
5. Leave at least **0.6 mm** of solid plastic behind each pocket. If the plate is too thin for that, make it thicker locally (a raised pad on the inside face) rather than making the pocket shallower.
6. Remove any countersinks or through-holes at the magnet locations so that the magnets are hidden inside.

## Task 3 — Plate alignment nubs

Magnets hold the plate on but don't stop it sliding sideways.

1. Add **3–4 pegs per plate half** on the plate's top face: **3 mm diameter, 2 mm tall**.
2. Add matching holes in the case where the plate meets it: **3.4 mm diameter (0.2 mm clearance per side), 2.3 mm deep**.
3. Place them near magnets but not touching them, at least 3 mm apart, wherever the case has solid material to receive them.

## Task 4 — Split the bottom plate

1. Split the plate into two pieces that each fit within 250 × 250 mm.
2. **Offset the plate split from the case split by at least 25 mm**, so that the seams don't line up and the plate braces the case seam.
3. Join the two plate halves with a **dovetail or lap joint**, about 15 mm of overlap, designed to be glued. Keep the plate's underside flat.

## Constraints

- Don't move, rotate or resize any switch cutout, keycap clearance, the USB cutout or the nice!nano holder.
- Every part must print flat-side-down on the bed. Mention any area that would need supports.
- Hole and pocket tolerances above are for PLA or PETG on a 0.4 mm nozzle.

## Deliverables

1. `out/case_left.step`, `out/case_right.step`, `out/plate_left.step`, `out/plate_right.step`, each with a matching `.3mf` or `.stl`.
2. `mods.py`, rerunnable, with all dimensions as constants at the top.
3. A short `out/REPORT.md` covering:
   - the final split positions for the case and the plate
   - the bounding box of each part
   - the magnet pocket locations (count and coordinates)
   - any bosses you thickened, filled or skipped
   - anything you couldn't do, and why

## Verification (do this before reporting done)

- Re-import every exported STEP file and confirm it is a single valid solid.
- Confirm that each part's bounding box fits within 250 × 250 mm in XY.
- Confirm that each case magnet pocket is directly over a plate pocket (within 0.1 mm in XY) when the plate is in its assembled position.
- Confirm that the cut doesn't intersect the USB cutout or the controller holder.
- Render a PNG preview of each part, viewed from the top and from the bottom, to `out/previews/`.
