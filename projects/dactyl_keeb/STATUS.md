# Dactyl keeb: print status

**All parts printed as of 2026-12-04.** They match the current `mods.py` output: on 2026-12-04 I compared the meshes inside each .3mf with the STLs.

| Part | Project | Notes |
|---|---|---|
| case_left, case_right | `case_*.3mf`, `--supports auto` | Supports got stuck in the magnet pockets. See the blind-pocket rule in CLAUDE.md |
| plate_left, plate_right | `plate_*.3mf` | plate_left includes the countersink fix |
| holder v2 | `holder.3mf` | **Printed 2026-12-04 with Ø4.1 pegs (0.1 mm/side): board fit perfect, but pegs too tight and 2 snapped off in the bosses on removal.** v3 (Ø4.0 pegs at 0.15 mm/side, 5.6 x 3.3 mm arm to the far peg tab) was printed; its corner lips and front wall blocked the 2 end pin holes on each side (2026-12-05). **v4 printed 2026-12-05 and fits the SuperMini perfectly (user)**: lips removed, front wall cut down to Z 7.3, and the floor slots under the pin rows go right through, from the front wall out through the USB end; the wires hold the board down. Same narrower tray (18.04 mm) for the SuperMini nRF52840. The v1 holder inside `plate_right_holder.3mf` is superseded, and `--check` flags that file as stale (expected) |
| keycaps | `keycaps.3mf` (from `1u blank keycap.step` and `1u homing keycap.step`, a third-party download that isn't in the repo: put your own 1u keycap STEPs in this folder) | 62 blanks **upside down** (flat top on the bed) plus 2 homing caps upright, on one plate. This orientation worked well, so use it again |

These defects don't matter, so don't chase them:
- a 0.03 mm overlap between holder and case
- a fin on the holder thinner than one line width
- open edges in `case_left.stl`

All of them printed fine.

For a reprint or a v2, regenerate with `mods.py` and rebuild only the parts the user names.

## Assembly guide and wiring
- `assembly-guide.html` (tracked; it used to live in the gitignored `out/`) is the build manual, also published as the "Dactyl Unibody Assembly" artifact.
- Its wiring map, cut list and controller pinout come from `wiring.py` (switch positions from the CAD). Re-run it after changing the matrix.
- 2026-12-05: the thumb keys moved to the free R4/R5 slots nearest their columns (longest thumb jumper went from ~107 mm to ~54 mm). Nothing is wired yet. Use the overlay in step 8 of the guide, not an earlier one.
- 2026-12-08: row wires moved from north of each switch (no room for the top row against the case wall) to across each switch's south half, 2.5 mm in from its south edge (`ROW_Y` in `wiring.py`). Diodes now point south from pin B beside the centre post. Row/column crossings sit on the switch, ~7 mm from pin A. Cut list changed by ≤20 mm per row; sleeve count unchanged (46).
- Controller is a SuperMini nRF52840 (user's photo, 2026-12-05): 13 holes per side (an extra B-/B+ row on top), printed with port names (`031` = P0.31), holes ~1.0 mm from both board ends, board ~32.6 x 17.9 mm. The guide's pinout uses these names. The user plans pin headers, pins down into the holder's floor slots (Dupont plugs don't fit under the switches).
- 2026-12-13: **all 6 rows wired** in bare copper (user). Columns switched to black 28 AWG stranded, one insulated piece per column (hops included), stripped in a ~3 mm window at each pin A, so no heat-shrink sleeves. Cut list: ~4.6 m black including runs.
- 2026-12-13: R4's row wire was soldered through spc (L) and entr (R) as well (user's choice, kept). They moved to R4C1 and R4C10, R4's free columns, because their planned C4/C7 slots collided with the alts on R4. R4 now has 10 keys and R5 has 4 (del, ctrl, ctrl, fn); the firmware overlay changed. Override in `wiring.py` after the thumb assignment.
- 2026-12-14: **ZMK firmware flashed** (v0.3, `nice_nano_v2` + shield `dactyl_unibody`, BLE off, USB only). Source in `zmk/`; build with `sh zmk/build.sh` (Docker via colima, workspace cached in `out/zmkws`), then double-tap RST (or fn+tab) and copy `out/dactyl_unibody.uf2` onto the NICENANO drive. The SuperMini shipped with the nice!nano UF2 bootloader 0.6.0 (S140 6.1.1). C10/C11 are on the NFC pins: the overlay sets `&uicr { nfct-pins-as-gpios; }`. Key test not done yet.
- 2026-12-14: **Key test: only 1, q, s, x, ←, del worked**, the keys where each row's controller run joins. Cause: the "bare" 18 AWG row wire (FIVEIZERO jewelry copper) has a clear coating; the multimeter shows no continuity along it. Every row joint (including those 6 keys and the red hop links) needs the wire burnt clean (400–420 °C, flux) or sanded bare beside the joint and resoldered. Columns, controller and firmware are fine.
- 2026-12-15: 57/62 keys after the burn-off fix. **C11 (- = \ right-shift) dead although its whole path meters fine; a live jumper from the 010 hole to 031 doesn't register either, so P0.10 is unusable on this board** (C10 on P0.09, the other NFC pin, works). C11 moves to the spare middle pad P1.01 (`101`); the overlay uses `&gpio1 1`. The guide's pinout still shows 010. caps (R2C0) is still open.
- 2026-12-15: **All 62 keys work** (key tester all green, caps included) after C11 moved to `101`. fn+tab (`&bootloader`) enters the bootloader (the first try failed, a later one worked). `zmk/build.sh` needs Docker: run `colima start` first.
- 2026-12-15: **ZMK Studio enabled**: `CONFIG_ZMK_STUDIO=y`, snippet `studio-rpc-usb-uart` (in `build.sh`), physical layout `dactyl_unibody-layouts.dtsi` generated by `zmk/gen_layout.py` from the CAD key positions, unlock = fn+\, 3 reserved layers. Keymap edits made in Studio live on the board, not in `dactyl_unibody.keymap`.
- 2026-12-15: **Wrist rests** in `wrist_rest/`: two free-standing PLA pads, angular like the case (flat tented top, 5 mm chamfers, cut corners), back face following the case footprint at 1 mm (0.9 mm min measured, no overlap). Both on one plate with lightning infill 10%, 4 top / 2 bottom layers: 2h49m, 96 g. Not printed yet.

## Lessons for a rebuild
The general rules these taught are in the root CLAUDE.md; the details are here.
- **Peg clearance** (holder, 2026-12-04): Ø4 x 4 mm vertical pegs in a printed Ø4.3 hole. 0.2 mm per side was loose; 0.1 mm was so tight that pegs snapped off along the layer lines when the holder was pulled off. 0.15 mm per side (v3/v4) is right.
- **Thin links**: an early holder was "one body" in the mesh but joined only by a ~0.1 mm sliver, and it printed in two pieces.
- **Blind magnet pockets**: the case's magnet pockets open downward, and `--supports auto` filled them with support that wouldn't come out, even under a short bridge.
- **Row wire**: the "bare copper" jewelry wire (FIVEIZERO, 18 AWG) is lacquered. Solder sat on it without contact, so only the keys where each row's controller run joined a diode leg worked. Check continuity along the wire with a meter, or tin a test spot, before wiring.
- **Controller**: P0.10 is dead on this SuperMini; C11 moved to P1.01.
