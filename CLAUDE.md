# Agentic 3D printing workspace

Design parts in code, check them visually, and hand off a ready-to-print Bambu Studio project.

## Printer
- **Bambu Lab X2D**: dual nozzle, 0.4 mm on both, build volume 256 × 256 × 256 mm (left nozzle height 261).
  - The **right nozzle cannot reach x < 20.5 mm**. Keep anything printed with the right nozzle (support interfaces) and the prime tower away from the far left edge.
- **AMS Pro 2**.
- **Left nozzle (filament slot 1): Bambu PLA Basic**. This is the part material for everything unless the user says otherwise.
- **Right nozzle (filament slot 2): Bambu Support For PLA**. Use it for **support interfaces only**. The support body stays PLA to save the expensive material. Never use it for part geometry.

## Workflow
1. **Model** in `models/<name>/model.py` using **build123d** (units are mm). Copy `models/_template/model.py` to start. It ends with `export(part)` from `tools/export.py`, which writes the STL and STEP to `out/`, cleans tessellation slivers so the STL is watertight, and prints size, volume, grams, watertight and body count.
   `uv run models/<name>/model.py`
2. **Look at it**: `uv run tools/render.py models/<name>/out/<name>.stl`, then Read the `_views.png` (iso, front, right, top, bottom and a stats panel).
   - Check dimensions, orientation, **watertight / open edges, body count and any thin-link warning** before going further. Iterate here.
   - **Measure, don't guess**: use `tools/measure.py` for pocket widths, wall positions, clearances and hole sizes. Never hand-roll build123d boolean probes; they take minutes.
3. **Build the project + estimate**:
   `uv run tools/make_project.py models/<name>/out/<name>.stl [--supports auto] [--layer 0.16] [--set wall_loops=4] [--copies 4] [--open]`
   - `--layer` takes exactly `0.12`, `0.16`, `0.20` or `0.24` (not `0.2`).
   - This writes `<name>.3mf` plus an `<name>.estimate.json` sidecar (source hashes) next to the model, with the X2D, filaments, nozzle map and support settings filled in.
   - Defaults: with `--supports off` it uses PLA only; with `--supports auto` it uses PLA plus Support For PLA.
   - It prints one summary line per project: time, grams per filament with **nozzle**, plates and instances, then `OK` or `!! problem`. Anything after `!!` (wrong nozzle map, spilled onto plate 2, failed estimate) must be fixed or reported. Full JSON with `--json`.
4. **The user prints from the Bambu Studio GUI**: open the .3mf (`--open`), sync the AMS, choose **Custom** nozzle mapping (not filament-saving), then Slice → Print.

### Important: CLI G-code is for estimates only
The Bambu Studio 2.9 CLI handles dual-nozzle setups badly. `make_project.py` patches the 3MF so the estimate is right, but **never send CLI-sliced G-code to the printer**. Claude also never starts prints. The user always slices and sends from the GUI.
The CLI quirks and the reasons for the 3MF patching are in **`docs/bambu-cli.md`**. Read it before touching the patch code, or if estimates break after a Bambu Studio update.

## Tools
Run any of them with `-h` for full recipes; don't read the source just to learn the flags.

| file | purpose |
|---|---|
| `tools/export.py` | `export(part)` from model.py: STL + STEP to `out/`, mesh cleanup, summary line |
| `tools/render.py` | PNG views of STL/STEP/3MF (including Bambu/MakerWorld project 3MFs, whole plate), plus stats and thin-link and bed-fit checks. `--scene a.stl b.stl` puts several parts in one image with a colour each. `--detail top` gives one high-res view for text and logos |
| `tools/measure.py` | fast geometry queries on STL/STEP/3MF (cached): `info`, `bodies` (min wall, thin links), `section --z V [--png]`, `probe --axis x --at Y,Z`, `gap A B` (interference/clearance), `tree file.step` (labels, hole diameters). `--json` on all |
| `tools/make_project.py` | build the .3mf and CLI estimate (see recipes below) |
| `tools/meshops.py` | library for editing imported meshes (see "Imported models" below): `read_3mf_parts` (parts, names, extruders and Bambu text objects of any 3MF), `free_bands` + `remove_slab` (resize along an axis without touching features), `boolean` (manifold3d union/difference/intersection, seconds) |
| `tools/fontcheck.py` | compare fonts for a word at print size: width, pieces, % of strokes under 0.8 mm, true-scale PNG; flags names that fell back to Arial |
| `tools/flatten_profiles.py` | regenerates `profiles/system/*.json` from the Bambu Studio app. Re-run after updating Bambu Studio, or to add presets (edit `WANTED`) |

`make_project.py` recipes:
- Per-model count and rotation: `"keycap.step:62:flip" homing.step:2` or `part.stl:rx=90,rz=45:3`. STEP files are converted to STL automatically.
- One project per file: `a.stl b.stl c.stl --each [--out DIR]`. Use this instead of shell loops.
- Two-colour PLA on the left nozzle: `base.stl text.stl --filaments pla,pla --assemble --part-filaments 1,2 --colour FFFFFF,202020`
  - `--assemble` keeps the parts' relative positions and drops the whole assembly onto the bed, so export all parts in one shared frame.
  - Inlaid (flush) text in a second colour: a text part DEPTH (0.4 mm) thick that **overlaps** the main part, listed **last**. Bambu gives the last part the overlap, so no boolean is needed. Check that slot 2 gets more than 0 g in the summary (`projects/scratch/glasses_case`).
  - Even a 2-layer colour change gets a prime tower (~0.15 g here). That's fine; don't try to remove it.
- Staleness: `--check [DIR...]` (defaults to `models/` and `projects/`, exit 1 if stale). Run it after any geometry change. Directory scans skip source 3MFs (outside `out/`, no sidecar).
- Any process key can be overridden with `--set key=value`; the names come from `profiles/system/*.json`.
- Never run the Bambu CLI by hand. It drops `result.json` in the cwd and needs the 3MF patching.

## FDM design rules of thumb (PLA, 0.4 mm nozzle)
- **Orientation first**: put the largest flat face on the bed. Layer lines are the weak direction, so orient for strength along the load path.
- Overhangs up to ~45° are fine without support. Bridges up to ~10 mm are fine. Beyond that, add a chamfer or teardrop instead of support where possible, or use `--supports auto`.
- With Support For PLA interfaces the supported surfaces come out nearly smooth, so supports are cheap in effort but cost time and filament swaps.
- Minimum wall about 0.8 mm (2 lines); 1.2 mm or more for strength. Minimum feature about 0.4 mm.
- **Clearances**: 0.2 mm per side for sliding fits, 0.1 mm for press fits, 0.3–0.4 mm for print-in-place moving parts.
  - Removable vertical pegs: use **0.15 mm per side** (measured on this printer with Ø4 mm pegs: 0.2 was loose, and at 0.1 the pegs snapped off in the holes, since vertical pegs break along the layer lines).
- Holes print slightly undersize: add about 0.1–0.2 mm to the diameter for bolt holes. Horizontal holes print best as teardrops.
- Use chamfers (not fillets) on bottom edges to avoid elephant-foot and overhang issues. Fillets are fine on vertical and top edges.
- Heat-set inserts (M3): hole about 4.0–4.2 mm diameter, depth = insert length + 1 mm.
- Text: embossed or debossed at least 0.6 mm deep, at least 5 mm tall for legibility.
  - Known-good macOS fonts: `Avenir Next` (sans, regular or bold) and `Menlo` (mono). Script: **Brush Script MT** (`font_path="/System/Library/Fonts/Supplemental/Brush Script.ttf"`), 3% hairline at 13 mm. Snell Roundhand and Zapfino are ~40% hairline and lose letters. Run `tools/fontcheck.py` before choosing any other font.
  - Pass a `.ttf` path rather than a font name: OCCT silently swaps an unknown name for Arial (Savoye LET did).
  - Script glyphs overlap where they join: fuse the extruded solids (`solids[0].fuse(*solids[1:])`), or the text exports as one body per letter.
  - Fonts can't extrude emoji or symbols. Draw them as sketches instead (gift_card draws its heart).
  - Thicken hairline logo strokes to at least 0.8 mm.
- **Supports fill blind pockets.** With `--supports auto`, small pockets that open downward (magnet, nut or peg pockets on a face that sits on the bed or faces down) get filled with support that won't come out, even when the ceiling is a short bridge. Design them out: flip the part, make the pocket open upward, or give it a bridgeable flat or teardrop ceiling. Otherwise tell the user to paint a support blocker there in the GUI. Never claim a pocket "needs no support" without checking the support preview.
- **Glued-in magnets** (e.g. 6 x 2 mm discs, CA glue): pocket Ø MAGNET_D + 0.4 x MAGNET_T + 0.1 deep, opening upward at the mating face, with ≥ 0.8 mm skin to the outside and a 1.2 mm post wall. Tell the user how to get the polarity right: let each pair snap together, mark both outer faces, and glue each magnet marked face down.
- **Print-in-place hinges need the axis in the rim plane** for two halves that lie flat and close rim to rim. If the halves print rim-down, that plane is the bed, so use a double hinge: two axes above the bed joined by short links (`projects/scratch/clamshell_container`).
- **"One body" doesn't mean printable.** A 0.1 mm sliver counts as connected, and a part like that prints in two pieces. Check thin links and minimum wall (render.py and `measure.py bodies` both warn).

## Conventions
- **`models/<name>/`** is for parts designed from scratch here: `model.py` writes to `out/`.
- **`projects/<name>/`** is for imported CAD and multi-part builds (e.g. `dactyl_keeb`, from a Cosmos STEP export). The source STEP stays untouched. A `mods.py` regenerates everything in `out/`, including `out/REPORT.md`. **Read `STATUS.md` (what's been printed), `out/REPORT.md` and any spec `.md` in the folder first.** Run multi-part pre-print checks inside the driver: single valid solid per part, fits the bed, pairwise interference, thin links. A pre-print review subagent has caught real bugs here, so run one before the user prints a multi-part build.
- **`projects/scratch/` is gitignored**: it holds builds of other people's models, which aren't ours to share, so it only exists on the owner's machines. Its worked examples, referenced below, are glasses_case (inlaid text, slab resize, `remove_latch`, `closed_lid`), clamshell_container (double hinge) and wire_coiler. Third-party files inside a shared project (like the dactyl keycap STEPs) are gitignored too; note where to get them in the project's STATUS.md.
- **Imported models** (MakerWorld/Printables downloads, e.g. `projects/scratch/glasses_case`):
  - Copy the downloads from `~/Downloads` into the project folder (the plain STL zip **and** the profile 3MF: names, text and per-part colours only live in the 3MF). Give the folder a snake_case name; download names are full of `+` and spaces.
  - Read them with `meshops.read_3mf_parts`. trimesh's own 3MF loader mangles Bambu projects (each part becomes copies of the whole file). Bambu text objects show up as parts with `text` (string, font, size, depth) and a mesh you can replace.
  - Edit the mesh, don't remodel it. Resize by deleting a vertex-free slab (`free_bands`, then `remove_slab`) so hinges and latches stay exact. Replace a feature by slicing it out and rebuilding that section in build123d (`glasses_case/mods.py`: `remove_latch`). Add or cut with `meshops.boolean`.
  - Print-in-place hinged cases: check the closed state by rotating the lid 180° about the hinge axis and intersecting it with the base; magnet pockets must line up and the overlap must be 0 (`closed_lid` in `glasses_case/mods.py`).
  - Use the designer's profile settings (layer, walls, infill) from the 3MF's `Metadata/project_settings.config` unless the user says otherwise.
- **After any geometry change, rebuild the project for every affected part**, not just the one you were looking at. Then run `make_project.py --check <out dir>` to confirm nothing is stale. A stale .3mf nearly went to print once.
- **Always open the rebuilt .3mf in Bambu Studio after a change** (`--open` on the final build, or `open <file>.3mf`), without being asked. If an older copy is already open, tell the user not to save it when Bambu Studio asks.
- **"Queue it up" / "print it"** means: build the .3mf with `--open`, then tell the user which AMS slot goes to which filament and to pick **Custom** nozzle mapping (not filament-saving). Don't lecture about Claude not being able to print.
- **Commit every change**, without asking, as soon as it is built and checked: each design iteration, tool fix or doc update gets its own commit, so any step can be rolled back. Uncommitted work has been lost before. Commit straight to `main`.
  - Use **Conventional Commits**: `type(scope): summary`, with type `feat`, `fix`, `refactor`, `docs`, `chore` or `build`, and the model or project name as scope, e.g. `feat(wire_coiler): hollow half-shells`, `fix(make_project): nozzle map for 2 filaments`, `docs: commit policy`.
  - Commit sources (`model.py`, `mods.py`, source STL/STEP/3MF), not generated `out/`.
- **Keep learnings in this repo, not in Claude's auto-memory.** The user works across several devices, and the repo is shared. Put general rules here in CLAUDE.md, tool and slicer quirks in `docs/`, and everything about one project in its own folder: state, lessons and history in `STATUS.md` (or a comment in `model.py`), guides and other docs beside them. A part made for a project (e.g. the dactyl wrist rest) lives in that project's folder, not in `models/`. Keep project stories out of this file: write the general rule here and the story in the project.

## Gotchas
- Never name scratch scripts after stdlib modules: an `inspect.py` broke `import build123d`.
- The shell is zsh: unquoted `$var` is not word-split, so `a="--supports auto"; cmd $a` passes one argument. Use arrays, or call the command explicitly.
- build123d: `Shape.is_valid` is a property, not a method. `a & b` returns `None` when the intersection is empty.
- trimesh: `Path3D.to_planar` is deprecated, use `to_2D`. Sectioning needs shapely, which is installed.
- numpy 2: `np.cross` on 2D vectors raises an error. Write `a[0]*b[1] - a[1]*b[0]`.
- `uv add <package>` can be blocked by the permission classifier. If it is, ask the user (AskUserQuestion) rather than working around the missing package. lxml and manifold3d are installed.
- Never measure by intersecting tiny boolean boxes (190–300 s per probe). Use `tools/measure.py`.
- Retail sites such as Amazon block fetches. Ask the user for caliper measurements or a screenshot.
- One folder per part or project under `models/`. `model.py` is the source of truth, and `out/` is generated and gitignored. Put key dimensions as named constants at the top of `model.py` so they're easy to tweak.
- When the user gives measurements of a real object, record them in the model file with a comment saying where they came from.
