"""Build a ready-to-print Bambu Studio project (.3mf) for the X2D from STL/STEP files,
run a CLI estimate slice (time / grams / nozzle map / plate previews), and check
projects for staleness.

Recipes
-------
Single part (PLA only, one filament, left nozzle):
    uv run tools/make_project.py models/foo/out/foo.stl

Supports (PLA body, Support For PLA interfaces on the right nozzle):
    uv run tools/make_project.py models/foo/out/foo.stl --supports auto

Several copies of everything (arranged on the plate):
    uv run tools/make_project.py models/foo/out/foo.stl --copies 4

Per-model counts and rotation, MODEL[:COUNT][:flip | :rx=..,ry=..,rz=..]
(degrees, applied X then Y then Z about fixed axes, then laid flat on z=0;
 quote paths that contain spaces; a path that exists as typed is never split):
    uv run tools/make_project.py "keys/1u blank keycap.step:62:flip" "keys/1u homing keycap.step:2" \\
        --out keys/keycaps.3mf
    uv run tools/make_project.py bracket.stl:rx=90,rz=45:3

One project per model (named after each model's stem, beside it or in --out DIR):
    uv run tools/make_project.py out/plate_left.stl out/plate_right.stl out/holder.stl --each
    uv run tools/make_project.py out/case_left.stl out/case_right.stl --each --supports auto --out build/

Two-colour PLA (both slots on the LEFT nozzle, parts kept in place as one object):
    uv run tools/make_project.py base.stl text.stl --filaments pla,pla --assemble \\
        --part-filaments 1,2 --colour FFFFFF,202020

Staleness check (no slicing; exit code 1 if anything is stale):
    uv run tools/make_project.py --check projects/dactyl_keeb/out
    uv run tools/make_project.py --check            # all of models/ and projects/

Output: one summary line per project, e.g.
    case_left.3mf: 7h24m  PLA Basic 149.2 g (left)  Support For PLA 19.1 g (right)  plates=1 instances=1  OK
Anything other than OK is a problem: wrong nozzle map, spill onto plate 2+, slicer
warnings, failed estimate. --json prints the full report. Each project also gets a
<name>.estimate.json sidecar (estimate, args, source sha256/mtime) used by --check.

Filament slots (default: pla with --supports off, pla,support with --supports auto):
    pla     = Bambu PLA Basic        -> LEFT nozzle
    support = Bambu Support For PLA  -> RIGHT nozzle (support interfaces only)

WHY a project and not G-code: Bambu Studio's CLI (v2.9) cannot apply a manual
filament->nozzle map on dual-nozzle printers. It maps everything to the left
nozzle and emits `T1 H-1` toolchanges. CLI G-code is for ESTIMATES ONLY. The
real slice + send happens in the Bambu Studio GUI, which computes nozzle
groups correctly from the project settings this script writes.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from glob import escape as glob_escape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SYS = ROOT / "profiles" / "system"
BAMBU = "/Applications/BambuStudio.app/Contents/MacOS/BambuStudio"

MACHINE = "Bambu Lab X2D 0.4 nozzle"
PROCESSES = {
    "0.12": "0.12mm High Quality @BBL X2D",
    "0.16": "0.16mm High Quality @BBL X2D",
    "0.20": "0.20mm Standard @BBL X2D",
    "0.24": "0.24mm Standard @BBL X2D",
}
# kind -> (preset, nozzle: 1 = left, 2 = right, display colour)
# colours are cosmetic only; AMS sync in the GUI overrides them
KINDS = {
    "pla": ("Bambu PLA Basic @BBL X2D 0.4 nozzle", "1", "#FFFFFF"),
    "support": ("Bambu Support For PLA @BBL X2D 0.4 nozzle", "2", "#2850E0"),
}
EXTRA_COLOURS = ["#202020", "#E0B8B0", "#C03030", "#30A050"]  # for repeated kinds
FILAMENTS = [KINDS["pla"][0], KINDS["support"][0]]  # set from --filaments in main()
NOZZLES = ["1", "2"]
COLOURS = ["#FFFFFF", "#2850E0"]
NOZZLE_NAMES = {"1": "left", "2": "right"}
SOURCE_EXTS = {".stl", ".step", ".stp", ".obj"}

# Bambu's own recommendation when a dedicated support material is the interface:
# zero top gap, dense interface, no independent support layer height.
SUPPORT_ON = {
    "enable_support": "1",
    "support_filament": "0",            # support body: default (PLA, saves Support filament)
    "support_interface_filament": "2",  # interface: Support For PLA
    "support_top_z_distance": "0",
    "support_bottom_z_distance": "0",
    "support_interface_spacing": "0",
    "support_interface_top_layers": "3",
    "independent_support_layer_height": "0",
}


class BuildError(Exception):
    pass


def load_json(p: Path) -> dict:
    return json.loads(p.read_text())


def show(p: Path) -> str:
    """Path for display: relative to the repo, else to cwd, else absolute."""
    p = Path(p).resolve()
    for base in (ROOT, Path.cwd()):
        try:
            return str(p.relative_to(base))
        except ValueError:
            pass
    return str(p)


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).isoformat(timespec="seconds")


def short(ts: float | str) -> str:
    if isinstance(ts, str):
        ts = dt.datetime.fromisoformat(ts).timestamp()
    return dt.datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")


def fmt_minutes(m: float) -> str:
    h, mm = divmod(int(round(m)), 60)
    return f"{h}h{mm:02d}m" if h else f"{mm}m"


# --------------------------------------------------------------------------- model specs

@dataclass
class Spec:
    path: Path
    count: int = 1
    rot: tuple[float, float, float] | None = None  # degrees about X, Y, Z
    raw: str = ""
    load_path: Path | None = None  # what the CLI actually loads (temp STL if rotated)

    def describe(self) -> str:
        s = show(self.path)
        if self.count != 1:
            s += f" x{self.count}"
        if self.rot:
            s += " rot(%g,%g,%g)" % self.rot
        return s


def _parse_mods(tokens: list[str]) -> tuple[int, tuple | None]:
    count, rot, rotated = None, [0.0, 0.0, 0.0], False
    for tok in tokens:
        if re.fullmatch(r"\d+", tok):
            if count is not None:
                raise ValueError(f"count given twice (':{tok}')")
            count = int(tok)
            if count < 1:
                raise ValueError("count must be >= 1")
            continue
        for item in tok.split(","):
            item = item.strip()
            if item == "flip":
                rot[0] += 180
                rotated = True
            elif m := re.fullmatch(r"r([xyz])=(-?\d+(?:\.\d*)?)", item):
                rot["xyz".index(m.group(1))] += float(m.group(2))
                rotated = True
            else:
                raise ValueError(f"bad modifier '{item}' (want COUNT, flip or rx=/ry=/rz=)")
    return (count or 1), (tuple(rot) if rotated else None)


def parse_spec(s: str) -> Spec:
    """MODEL[:COUNT][:flip|:rx=..,ry=..,rz=..]. A path that exists as typed wins;
    otherwise the longest existing ':'-prefix is the path and the rest are modifiers."""
    if Path(s).is_file():
        return Spec(Path(s).resolve(), raw=s)
    parts = s.split(":")
    for k in range(len(parts) - 1, 0, -1):
        prefix = ":".join(parts[:k])
        if prefix and Path(prefix).is_file():
            try:
                count, rot = _parse_mods(parts[k:])
            except ValueError as e:
                raise SystemExit(f"model '{s}': {e}")
            if rot and Path(prefix).suffix.lower() == ".3mf":
                raise SystemExit(f"model '{s}': rotation is not supported for .3mf inputs")
            return Spec(Path(prefix).resolve(), count, rot, raw=s)
    raise SystemExit(f"model not found: '{s}'")


def prepare(spec: Spec, td: Path, i: int) -> Path:
    """Path for the CLI to load. The CLI can't read STEP, so STEP becomes a temp STL
    (source placement kept); rotated models become a temp STL laid flat on z=0."""
    is_step = spec.path.suffix.lower() in (".step", ".stp")
    if not spec.rot and not is_step:
        return spec.path
    d = td / f"m{i}"
    d.mkdir()
    out = d / f"{spec.path.stem}.stl"  # keep the stem so the object name stays readable
    if is_step:
        from build123d import export_stl, import_step
        export_stl(import_step(str(spec.path)), str(out))
        if not spec.rot:
            return out
    import numpy as np
    import trimesh

    mesh = trimesh.load(out if is_step else spec.path, force="mesh")
    rx, ry, rz = np.radians(spec.rot)
    mesh.apply_transform(trimesh.transformations.euler_matrix(rx, ry, rz, "sxyz"))
    mesh.apply_translation([0, 0, -mesh.bounds[0][2]])  # lay on z=0
    mesh.export(out)
    return out


def ground_assembly(specs: list[Spec], td: Path) -> None:
    """--assemble loads parts at their source placement and the CLI doesn't drop the
    assembly to the bed: anything below z=0 is silently sliced away (and the estimate still
    looks OK). Shift every part by the same dz so the assembly's lowest point is on z=0."""
    import trimesh

    meshes = [trimesh.load(s.load_path, force="mesh") for s in specs]
    dz = -min(m.bounds[0][2] for m in meshes)
    if abs(dz) < 1e-4:
        return
    print(f"  --assemble: moved all parts {dz:+.3f} mm in z so the assembly sits on the bed")
    for i, (s, m) in enumerate(zip(specs, meshes)):
        d = td / f"g{i}"
        d.mkdir()
        m.apply_translation([0, 0, dz])
        s.load_path = d / f"{s.path.stem}.stl"
        m.export(s.load_path)


# --------------------------------------------------------------------------- slicer

def build_process(layer: str, supports: str, support_type: str, extra: dict) -> dict:
    proc = load_json(SYS / f"{PROCESSES[layer]}.json")
    if supports == "off":
        proc["enable_support"] = "0"
    else:
        proc.update(SUPPORT_ON)
        proc["support_type"] = support_type
    proc.update(extra)
    proc["name"] = f"{PROCESSES[layer]} (agent)"
    return proc


def patch_3mf(path: Path) -> None:
    """Fix the parts the CLI gets wrong for dual-nozzle printers."""
    tmp = path.with_suffix(".patching")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "Metadata/project_settings.config":
                d = json.loads(data)
                n = len(FILAMENTS)
                d["filament_colour"] = COLOURS[:n]
                d["filament_map"] = list(NOZZLES)
                d["filament_map_mode"] = "Manual"
                # one n*n flush matrix (CLI writes a wrongly sized one)
                d["flush_volumes_matrix"] = [
                    "0" if r == c else "280" for r in range(n) for c in range(n)
                ]
                # n=1 only: the CLI wants one 1x1 block per nozzle (the GUI's own layout is
                # n*n per nozzle). A lone "0" segfaults in GroupReorder::prepare_flush_matrices.
                # n>=2 must stay n*n: n*n*2 makes the CLI fail with "Failed slicing the model".
                if n == 1:
                    d["flush_volumes_matrix"] *= 2
                # dual-nozzle state the CLI leaves empty on an unsliced export;
                # without it the slicer can't build nozzle groups.
                d.update({
                    "filament_map_2": d["filament_map"],
                    "filament_nozzle_map": [str(int(z) - 1) for z in NOZZLES],
                    "filament_volume_map": ["0"] * n,
                    "extruder_nozzle_count": ["1", "1"],
                    "extruder_nozzle_slot": ["0", "1"],
                    "extruder_nozzle_stats": ["Standard#1", "Standard#1"],
                    "extruder_nozzle_stats_new": ["Standard#1", "Standard#1"],
                    "extruder_nozzle_volume_type": ["Standard", "Standard"],
                })
                # right nozzle can't reach x < 20.5mm; CLI default tower is at x=15
                d["wipe_tower_x"] = ["200"]
                d["wipe_tower_y"] = ["200"]
                data = json.dumps(d, indent=4).encode()
            elif item.filename == "Metadata/model_settings.config":
                s = data.decode()
                maps = " ".join(NOZZLES)
                s = re.sub(r'(key="filament_map_mode" value=")[^"]*', r"\g<1>Manual", s)
                s = re.sub(r'(key="filament_maps" value=")[^"]*', rf"\g<1>{maps}", s)
                if 'key="filament_maps"' not in s:  # add to each plate if missing
                    s = s.replace(
                        "<plate>",
                        f'<plate>\n    <metadata key="filament_map_mode" value="Manual"/>'
                        f'\n    <metadata key="filament_maps" value="{maps}"/>',
                    )
                data = s.encode()
            zout.writestr(item, data)
    tmp.replace(path)


CLI_TIMEOUT = 900  # s


def run(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess:
    # cwd is always a temp dir: the CLI drops result.json (and more) wherever it likes.
    # Timeout: after the CLI crashes twice in a row, macOS shows a modal "reopen windows?"
    # alert on the next launch (the CLI opens a hidden GLFW window), which blocks forever.
    try:
        return subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, timeout=CLI_TIMEOUT)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(
            cmd, -1, "", f"Bambu CLI timed out after {CLI_TIMEOUT}s. If it crashed just before, macOS "
            "may be showing a 'reopen windows' alert for BambuStudio: dismiss it and retry.")


def plate_layout(project: Path) -> list[int]:
    """Instances per plate, from the project's model_settings.config."""
    with zipfile.ZipFile(project) as z:
        s = z.read("Metadata/model_settings.config").decode(errors="ignore")
    plates = re.findall(r"<plate>(.*?)</plate>", s, re.S)
    return [p.count("<model_instance>") for p in plates] or [0]


def estimate(project: Path, preview_dir: Path) -> dict:
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        out3mf = td / "sliced.3mf"
        r = run([BAMBU, "--debug", "1", "--slice", "0", "--outputdir", str(td),
                 "--export-3mf", out3mf.name, str(project)], cwd=td)
        res = load_json(td / "result.json") if (td / "result.json").exists() else {}
        plates = res.get("sliced_plates") or []
        err = res.get("error_string") or (r.stdout + r.stderr).strip()[-500:]
        if r.returncode < -1 and not res:
            err = f"CLI crashed (signal {-r.returncode}) {err}".strip()
        summary = {"return_code": r.returncode, "error": err}
        gcodes = sorted(td.glob("plate_*.gcode"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
        if gcodes:
            m = re.search(r"^; filament_map = (.*)$", gcodes[0].read_text(errors="ignore"), re.M)
            if m:  # 1 = left nozzle, 2 = right nozzle
                fm = m.group(1).split(",")
                summary["nozzles"] = {f"{i + 1}: " + FILAMENTS[i].split(" @")[0]: NOZZLE_NAMES.get(v, v)
                                      for i, v in enumerate(fm[:len(FILAMENTS)])}
        if plates:
            summary["plates_sliced"] = len(plates)
            summary["minutes"] = round(sum(p.get("main_predication", 0) for p in plates) / 60, 1)
            grams = {}
            for p in plates:
                for f in p.get("filaments", []):
                    grams[f["id"]] = grams.get(f["id"], 0) + f["total_used_g"]
            summary["filaments"] = [
                {"slot": i, "name": FILAMENTS[i - 1].split(" @")[0], "grams": round(g, 2)}
                for i, g in sorted(grams.items())
            ]
            warns = []
            for p in plates:
                w = p.get("warning_message") or p.get("warnings") or []
                for msg in [w] if isinstance(w, str) else w:
                    if msg:
                        warns.append(f"plate {p.get('id', '?')}: {msg}")
            summary["warnings"] = warns
        if out3mf.exists():
            # drop previews from an earlier build of this project (plate count may have shrunk)
            for old in preview_dir.glob(f"{glob_escape(project.stem)}_plate_*.png"):
                if re.fullmatch(rf"{re.escape(project.stem)}_plate_\d+\.png", old.name):
                    old.unlink()
            with zipfile.ZipFile(out3mf) as z:
                names = [n for n in z.namelist() if re.fullmatch(r"Metadata/plate_\d+\.png", n)]
                for name in sorted(names, key=lambda n: int(re.sub(r"\D", "", n))):
                    dst = preview_dir / f"{project.stem}_{Path(name).stem}.png"
                    dst.write_bytes(z.read(name))
                    summary.setdefault("previews", []).append(show(dst))
        return summary


# --------------------------------------------------------------------------- report

def problems(rep: dict) -> list[str]:
    out = []
    if rep["plates"] > 1:
        out.append(f"SPILLED onto {rep['plates']} plates {rep['instances_per_plate']}")
    est = rep.get("estimate")
    if est is None:
        return out
    if est.get("return_code") != 0 or "minutes" not in est:
        out.append(f"ESTIMATE FAILED (rc={est.get('return_code')}: {str(est.get('error', '')).strip()[:120]})")
    noz = est.get("nozzles")
    if not noz:
        out.append("nozzle map unknown")
    else:
        for f, got in zip(rep["filaments"], noz.values()):
            if got != f["nozzle"]:
                out.append(f"NOZZLE MAP: slot {f['slot']} {f['name']} -> {got}, want {f['nozzle']}")
    for w in est.get("warnings", []):
        out.append(f"WARNING {w}")
    return out


def summary_line(rep: dict) -> str:
    name = Path(rep["project"]).name
    est = rep.get("estimate")
    bits = []
    if est is None:
        bits.append("(no estimate)")
    elif "minutes" in est:
        bits.append(fmt_minutes(est["minutes"]))
        grams = {f["slot"]: f["grams"] for f in est.get("filaments", [])}
        noz = list((est.get("nozzles") or {}).values())
        names = [f["name"] for f in rep["filaments"]]
        for f in rep["filaments"]:
            where = noz[f["slot"] - 1] if f["slot"] <= len(noz) else "?"
            label = f["name"].removeprefix("Bambu ") + (f" #{f['slot']}" if names.count(f["name"]) > 1 else "")
            bits.append(f"{label} {grams.get(f['slot'], 0):.1f} g ({where})")
    else:
        bits.append("no estimate")
    bits.append(f"plates={rep['plates']} instances={rep['instances']}")
    probs = problems(rep)
    bits.append("!! " + "; ".join(probs) if probs else "OK")
    return f"{name}: " + "  ".join(bits)


# --------------------------------------------------------------------------- staleness

def sidecar_of(project: Path) -> Path:
    return project.with_name(project.stem + ".estimate.json")


def source_entry(spec: Spec, project: Path) -> dict:
    st = spec.path.stat()
    return {"path": str(spec.path), "rel": os.path.relpath(spec.path, project.parent),
            "sha256": sha256(spec.path), "mtime": iso(st.st_mtime),
            "count": spec.count, "rotation": list(spec.rot) if spec.rot else None}


def check_project(project: Path) -> tuple[str, list[str]]:
    """-> (status, reasons) with status 'stale', 'ok' or 'unknown'. No slicing."""
    side = sidecar_of(project)
    if side.exists():
        try:
            srcs = load_json(side).get("sources", [])
        except (json.JSONDecodeError, OSError) as e:
            return "unknown", [f"unreadable sidecar: {e}"]
        reasons = []
        for s in srcs:
            cands = [project.parent / s["rel"], Path(s["path"])] if s.get("rel") else [Path(s["path"])]
            p = next((c for c in cands if c.is_file()), None)
            if p is None:
                reasons.append(f"source missing: {s['path']}")
            elif sha256(p) != s["sha256"]:
                reasons.append(f"{p.name} changed since build (now {short(p.stat().st_mtime)}, "
                               f"built from {short(s['mtime'])})")
        return ("stale" if reasons else "ok"), reasons or [f"{len(srcs)} source(s) unchanged (sha256)"]
    # no sidecar: same-stem sources, plus source_file names recorded inside the 3MF
    cands = {p for p in project.parent.glob(glob_escape(project.stem) + ".*")
             if p.suffix.lower() in SOURCE_EXTS}
    try:
        with zipfile.ZipFile(project) as z:
            s = z.read("Metadata/model_settings.config").decode(errors="ignore")
        for name in set(re.findall(r'key="source_file" value="([^"]+)"', s)):
            p = project.parent / Path(name).name
            if p.is_file() and p.suffix.lower() in SOURCE_EXTS:
                cands.add(p)
    except (zipfile.BadZipFile, KeyError, OSError):
        pass
    if not cands:
        return "unknown", ["no sidecar and no matching source file"]
    t = project.stat().st_mtime
    newer = sorted((p for p in cands if p.stat().st_mtime > t), key=lambda p: p.name)
    if not newer:
        return "ok", [f"{', '.join(sorted(p.name for p in cands))} older than 3MF (no sidecar, mtime only)"]
    # A newer file may just be a regeneration with identical geometry (e.g. mods.py rewrites every
    # STL). Compare mesh volume + extents against the objects embedded in the 3MF before calling it stale.
    meshy = [p for p in newer if p.suffix.lower() in (".stl", ".obj")]
    steps_covered = all(p.with_suffix(".stl") in cands for p in newer if p.suffix.lower() in (".step", ".stp"))
    if meshy and steps_covered:
        sigs = embedded_signatures(project)
        changed = [p for p in meshy if not any(_sig_match(mesh_signature(p), s) for s in sigs)]
        if not changed:
            return "ok", [f"{', '.join(p.name for p in newer)} newer than 3MF but geometry matches "
                          f"(volume + extents; no sidecar)"]
        newer = changed
    return "stale", [f"{', '.join(p.name for p in newer)} newer than 3MF "
                     f"({short(max(p.stat().st_mtime for p in newer))} vs {short(t)}; no sidecar)"]


def _signature(verts, faces) -> tuple[float, tuple[float, ...]]:
    import numpy as np
    v = np.asarray(verts, float)
    tri = v[np.asarray(faces, int)]
    vol = abs(np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2])).sum()) / 6
    return vol, tuple(sorted(v.max(0) - v.min(0)))  # sorted: rotation on the plate doesn't matter


def _sig_match(a, b, rel=1e-3, ext_tol=0.02) -> bool:
    return abs(a[0] - b[0]) <= rel * max(a[0], 1) and all(abs(x - y) <= ext_tol for x, y in zip(a[1], b[1]))


def mesh_signature(p: Path):
    import trimesh
    m = trimesh.load(p, force="mesh", process=False)
    return _signature(m.vertices, m.faces)


def embedded_signatures(project: Path) -> list:
    """Volume/extent signature of every mesh object stored in a 3MF."""
    out = []
    with zipfile.ZipFile(project) as z:
        for n in z.namelist():
            if not (n.startswith("3D/") and n.endswith(".model")):
                continue
            s = z.read(n).decode(errors="ignore")
            for obj in re.findall(r"<mesh>.*?</mesh>", s, re.S):
                vs = re.findall(r'<vertex x="([^"]+)" y="([^"]+)" z="([^"]+)"', obj)
                ts = re.findall(r'<triangle v1="(\d+)" v2="(\d+)" v3="(\d+)"', obj)
                if vs and ts:
                    out.append(_signature(vs, ts))
    return out


def find_3mfs(targets: list[Path]) -> list[Path]:
    found = []
    for t in targets:
        t = t.resolve()
        if t.is_file():
            found.append(t)
        elif t.is_dir():
            for p in sorted(t.rglob("*.3mf")):
                rel = p.relative_to(t).parts
                if any(x.startswith(".") or x == "__pycache__" for x in rel[:-1]):
                    continue
                # builds live in out/ or have a sidecar; anything else is a source/download 3MF
                if "out" not in p.parts and not sidecar_of(p).exists():
                    continue
                found.append(p)
        else:
            raise SystemExit(f"--check: not found: {t}")
    return found


def do_check(targets: list[Path], as_json: bool) -> int:
    targets = targets or [ROOT / "models", ROOT / "projects"]
    results = []
    for p in find_3mfs(targets):
        status, reasons = check_project(p)
        results.append({"project": show(p), "status": status, "reasons": reasons})
    if as_json:
        print(json.dumps(results, indent=2))
    else:
        for r in results:
            print(f"{r['status'].upper():8} {r['project']}: {'; '.join(r['reasons'])}")
        n = sum(r["status"] == "stale" for r in results)
        print(f"{len(results)} project(s) checked, {n} stale"
              + (" -> rebuild them before printing" if n else ""))
    return 1 if any(r["status"] == "stale" for r in results) else 0


# --------------------------------------------------------------------------- build

def build(specs: list[Spec], out: Path, a, extra: dict) -> dict:
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for i, s in enumerate(specs):
            s.load_path = prepare(s, td, i)
        if a.assemble:
            ground_assembly(specs, td)
        proc_path = td / "process.json"
        proc_path.write_text(json.dumps(build_process(a.layer, a.supports, a.support_type, extra)))
        exp = td / "export"
        exp.mkdir()
        tmp3mf = exp / "project.3mf"
        cmd = [BAMBU, "--debug", "1", "--arrange", "1", "--orient", "1" if a.orient else "0",
               "--load-settings", f"{SYS / (MACHINE + '.json')};{proc_path}",
               "--load-filaments", ";".join(str(SYS / f"{f}.json") for f in FILAMENTS),
               "--outputdir", str(exp), "--export-3mf", tmp3mf.name]  # export path is relative to outputdir
        # the CLI rejects --repetitions here ("can not set repetitions when slice all"),
        # so load each model N times and let --arrange lay them out
        if a.assemble:
            slots = [int(x) for x in a.part_filaments.split(",")] if a.part_filaments else [1] * len(specs)
            objs = [{"path": str(s.load_path), "count": 1, "filaments": [f], "assemble_index": [c + 1],
                     "pos_x": [0], "pos_y": [0], "pos_z": [0]}  # 0 = keep source placement
                    for c in range(a.copies) for s, f in zip(specs, slots)]
            asm = td / "assemble.json"
            asm.write_text(json.dumps({"plates": [{"plate_name": "", "need_arrange": True, "objects": objs}]}))
            r = run(cmd + ["--load-assemble-list", str(asm)], cwd=td)
        else:
            r = run(cmd + [str(s.load_path) for _ in range(a.copies) for s in specs for _ in range(s.count)],
                    cwd=td)
        if r.returncode != 0 or not tmp3mf.exists():
            tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-15:])
            raise BuildError(f"project export failed (rc={r.returncode}):\n{tail}")
        patch_3mf(tmp3mf)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tmp3mf), out)

    per_plate = plate_layout(out)
    rep = {
        "project": show(out),
        "layer": a.layer,
        "supports": a.supports,
        "filaments": [{"slot": i + 1, "name": f.split(" @")[0], "preset": f,
                       "nozzle": NOZZLE_NAMES[NOZZLES[i]], "colour": COLOURS[i]}
                      for i, f in enumerate(FILAMENTS)],
        "plates": len(per_plate),
        "instances": sum(per_plate),
        "instances_per_plate": per_plate,
        "estimate": None,
    }
    if not a.no_estimate:
        rep["estimate"] = estimate(out, out.parent)
        rep["estimate"]["note"] = "CLI estimate only: never send CLI G-code to the printer"
    rep["problems"] = problems(rep)
    sidecar = {
        "project": out.name,
        "created": iso(dt.datetime.now().timestamp()),
        "tool": "tools/make_project.py",
        "argv": sys.argv[1:],
        "args": {"models": [s.raw for s in specs], "layer": a.layer, "supports": a.supports,
                 "support_type": a.support_type, "set": a.set, "orient": a.orient, "copies": a.copies,
                 "filaments": a.filaments, "colour": a.colour, "assemble": a.assemble,
                 "part_filaments": a.part_filaments, "each": a.each},
        "sources": [source_entry(s, out) for s in specs],
        "report": rep,
    }
    sidecar_of(out).write_text(json.dumps(sidecar, indent=2))
    return rep


def parse_colours(s: str | None, n: int, defaults: list[str]) -> list[str]:
    cols = list(defaults)
    if not s:
        return cols
    given = [c.strip().lstrip("#") for c in s.split(",")]
    if len(given) > n:
        raise SystemExit(f"--colour: {len(given)} colours for {n} filament slot(s)")
    for i, c in enumerate(given):
        if not re.fullmatch(r"[0-9A-Fa-f]{6}", c):
            raise SystemExit(f"--colour: '{c}' is not a RRGGBB hex colour")
        cols[i] = "#" + c.upper()
    return cols


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("models", nargs="*",
                    help="STL/STEP/3MF files, each MODEL[:COUNT][:flip|:rx=..,ry=..,rz=..]")
    ap.add_argument("--out", type=Path,
                    help="output .3mf (default: next to first model); a directory with --each")
    ap.add_argument("--layer", choices=PROCESSES, default="0.20")
    ap.add_argument("--supports", choices=["auto", "off"], default="off")
    ap.add_argument("--support-type", default="tree(auto)", help="tree(auto) | normal(auto)")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                    help="extra process overrides, e.g. --set wall_loops=4 --set sparse_infill_density=30%%")
    ap.add_argument("--orient", action="store_true", help="let Bambu auto-orient")
    ap.add_argument("--copies", type=int, default=1, help="multiply everything (on top of per-model counts)")
    ap.add_argument("--no-estimate", action="store_true")
    ap.add_argument("--open", action="store_true", help="open the project in Bambu Studio")
    ap.add_argument("--filaments", default=None,
                    help="comma list of filament kinds per slot (%s); default pla, or pla,support "
                         "with --supports auto" % ", ".join(KINDS))
    ap.add_argument("--colour", "--color", dest="colour", metavar="HEX[,HEX]",
                    help="display colour per slot, e.g. FFFFFF,202020 (cosmetic; AMS sync overrides)")
    ap.add_argument("--assemble", action="store_true",
                    help="merge all models into ONE object, keeping their relative positions")
    ap.add_argument("--part-filaments", default="",
                    help="with --assemble: comma list of filament slots, one per model (default all 1)")
    ap.add_argument("--each", action="store_true", help="build one project per model file")
    ap.add_argument("--check", nargs="*", type=Path, metavar="DIR_OR_3MF",
                    help="report stale projects (source changed since build); no slicing")
    ap.add_argument("--json", action="store_true", help="print the full JSON report")
    a = ap.parse_args()

    if a.check is not None:
        sys.exit(do_check(a.check + [Path(m) for m in a.models], a.json))
    if not a.models:
        ap.error("no models given")
    if a.each and a.assemble:
        ap.error("--each and --assemble don't mix")
    if a.copies < 1:
        ap.error("--copies must be >= 1")

    global FILAMENTS, NOZZLES, COLOURS
    if a.filaments is None:
        a.filaments = "pla,support" if a.supports == "auto" else "pla"
    kinds = [k.strip() for k in a.filaments.split(",")]
    for k in kinds:
        if k not in KINDS:
            ap.error(f"unknown filament kind '{k}' (choose from {', '.join(KINDS)})")
    if a.supports == "auto" and len(kinds) < 2:
        ap.error("--supports auto puts interfaces on slot 2: use --filaments pla,support")
    FILAMENTS = [KINDS[k][0] for k in kinds]
    NOZZLES = [KINDS[k][1] for k in kinds]
    COLOURS, spare = [], iter(EXTRA_COLOURS)
    for k in kinds:
        c = KINDS[k][2]
        COLOURS.append(next(spare) if c in COLOURS else c)
    COLOURS = parse_colours(a.colour, len(kinds), COLOURS)

    extra = dict(kv.split("=", 1) for kv in a.set)
    specs = [parse_spec(m) for m in a.models]

    if a.assemble:
        if any(s.count != 1 or s.rot for s in specs):
            ap.error("--assemble keeps source placement: per-model counts/rotation aren't supported "
                     "(use --copies, rotate in the model)")
        if a.part_filaments:
            slots = [int(x) for x in a.part_filaments.split(",")]
            if len(slots) != len(specs):
                ap.error("--part-filaments needs one slot per model")
            if max(slots) > len(kinds) or min(slots) < 1:
                ap.error(f"--part-filaments uses slot {max(slots)} but only {len(kinds)} filament(s) "
                         "are loaded (e.g. --filaments pla,pla)")

    if a.each:
        if a.out and a.out.suffix.lower() == ".3mf":
            ap.error("with --each, --out is a directory")
        jobs = [([s], ((a.out.resolve() if a.out else s.path.parent) / f"{s.path.stem}.3mf")) for s in specs]
    else:
        out = a.out.resolve() if a.out else specs[0].path.with_suffix(".3mf")
        if out.suffix.lower() != ".3mf":  # --out DIR
            out = out / f"{specs[0].path.stem}.3mf"
        jobs = [(specs, out)]

    reports, failed = [], 0
    for job_specs, out in jobs:
        try:
            rep = build(job_specs, out, a, extra)
        except BuildError as e:
            failed += 1
            msg = str(e)
            rep = {"project": show(out), "error": msg}
            if not a.json:
                print(f"{out.name}: FAILED  {msg.splitlines()[0]}"
                      + ("  (existing .3mf left untouched)" if out.exists() else ""))
                for line in msg.splitlines()[1:]:
                    print(f"    {line}")
        else:
            if rep["estimate"] and "minutes" not in rep["estimate"]:
                failed += 1
            if not a.json:
                print(summary_line(rep))
                print(f"    {rep['project']}  <- {', '.join(s.describe() for s in job_specs)}"
                      + (f"  x{a.copies} copies" if a.copies > 1 else ""))
                if rep["estimate"] and rep["estimate"].get("previews"):
                    print(f"    previews: {', '.join(rep['estimate']['previews'])}")
        reports.append(rep)

    # stale siblings in the output dir(s)
    built = {out.resolve() for _, out in jobs}
    stale = []
    for d in sorted({out.parent for _, out in jobs}):
        for p in sorted(d.glob("*.3mf")):
            if p.resolve() in built:
                continue
            status, reasons = check_project(p)
            if status == "stale":
                stale.append({"project": show(p), "reasons": reasons})
    if a.json:
        out_json = reports[0] if len(reports) == 1 else reports
        if stale:
            out_json = {"projects": reports, "stale_siblings": stale}
        print(json.dumps(out_json, indent=2))
    else:
        for s in stale:
            print(f"warning: stale sibling {s['project']}: {'; '.join(s['reasons'])}")
        if len(jobs) > 1:
            print(f"{len(jobs) - failed}/{len(jobs)} built OK")

    if a.open:
        for _, out in jobs:
            if out.exists():
                subprocess.run(["open", "-a", "BambuStudio", str(out)])
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
