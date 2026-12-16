# Bambu Studio CLI quirks (X2D dual nozzle)

Why `tools/make_project.py` patches the 3MF instead of slicing STLs directly. If slicing breaks after a Bambu Studio update, re-run `tools/flatten_profiles.py` first, then re-check the keys below. Bisecting this the first time took about an hour.

## The core problem (Bambu Studio 2.9, verified 2026-11-26)
The CLI can't honour a manual filament→nozzle map when it slices STLs directly. It puts everything on nozzle 1 and segfaults when `support_interface_filament=2`.

The workaround, which make_project does:
1. Export an unsliced 3MF.
2. Patch `Metadata/project_settings.config`:
   - `filament_map`, `filament_map_2` and `filament_nozzle_map`
   - the `extruder_nozzle_*` keys
   - the flush matrix
   - `wipe_tower_x=200`, because the right nozzle can't reach x < 20.5
3. Patch the plate `filament_maps="1 2"` in `Metadata/model_settings.config`.
4. Slice that 3MF for the estimate.

Flush matrix shape:
- **With 2 or more filaments it must be n×n.** A per-nozzle layout fails to slice.
- **With 1 filament it must be one block per nozzle (`["0","0"]`).** A 1×1 matrix segfaults in `GroupReorder::prepare_flush_matrices` (found 2026-12-04).

## Confirmed on hardware
- **2026-12-03:** GUI-sliced patched projects print correctly with PLA on the left nozzle and Support interfaces on the right (the dactyl case halves). In the GUI pick **Custom** nozzle mapping, not filament-saving.
- **2026-12-04:** `open -a BambuStudio` on a rebuilt .3mf that the GUI already has open loads the new version. The flipped keycaps printed flipped.
- `T1 H-1` toolchanges in CLI G-code look normal for the X2D (it has no hotend rack). CLI G-code is still never sent to the printer.

## Other CLI facts
- `--export-3mf` is always relative to `--outputdir`.
- `--repetitions` fails with "can not set repetitions when slice all". Load the model N times instead.
- `--load-assemble-list` keeps relative positions and a per-part filament (used for two-colour PLA).
  It also keeps the source z: the assembly is **not** dropped to the bed, so anything below z=0 is sliced away
  and the estimate still says OK. make_project shifts all parts by the same dz so the lowest point sits on z=0.
- The CLI can't load STEP ("Unknown file format"), so make_project converts STEP to a temporary STL first.
- The CLI drops `result.json` in its cwd or outputdir. make_project runs it from a temp dir; ad-hoc tests should too.
- After two CLI crashes in a row, the next launch can hang on a hidden macOS "reopen windows?" alert. make_project has a 900 s timeout and prints a hint.
