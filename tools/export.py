"""Export a build123d part to a cleaned STL (+ STEP) and print a one-line summary.

In a model.py run as `uv run models/foo/model.py`:

    import sys; sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))  # repo/tools
    from export import export
    stl = export(part)                     # -> models/foo/out/foo.stl + foo.step
    export(lid, "foo_lid", step=False)     # extra parts: give a name

The STL is re-saved after a trimesh cleanup (merge vertices, drop degenerate / duplicate faces, fix
normals). That removes the zero-length sliver edges build123d's tessellator sometimes leaves, which
otherwise make the mesh report watertight=False.
"""

import inspect
from pathlib import Path

import trimesh


def clean_mesh(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    """Merge coincident vertices, drop degenerate and duplicate faces, make the normals consistent."""
    mesh.merge_vertices()
    mesh.update_faces(mesh.nondegenerate_faces())
    mesh.update_faces(mesh.unique_faces())
    mesh.remove_unreferenced_vertices()
    mesh.merge_vertices()
    trimesh.repair.fix_normals(mesh)
    return mesh


def export(part, name: str | None = None, out_dir=None, step: bool = True,
           tolerance: float = 0.001, angular_tolerance: float = 0.1) -> Path:
    """Write <out_dir>/<name>.stl (cleaned) and, if step, <name>.step. Returns the STL path.

    part: a build123d Shape, or a list/tuple of them (exported as one Compound).
    name: defaults to the calling model.py's folder name. out_dir: defaults to <that folder>/out.
    """
    from build123d import Compound, export_step, export_stl

    caller = Path(inspect.stack()[1].filename).resolve().parent
    name = name or caller.name
    out = Path(out_dir) if out_dir else caller / "out"
    out.mkdir(parents=True, exist_ok=True)
    if isinstance(part, (list, tuple)):
        part = Compound(list(part))

    stl = out / f"{name}.stl"
    export_stl(part, str(stl), tolerance=tolerance, angular_tolerance=angular_tolerance)
    mesh = clean_mesh(trimesh.load(stl, force="mesh"))
    mesh.export(stl)
    if step:
        export_step(part, str(out / f"{name}.step"))

    e = mesh.extents
    solids = len(part.solids())
    msg = (f"{name}: {e[0]:.1f} x {e[1]:.1f} x {e[2]:.1f} mm, volume {mesh.volume / 1000:.2f} cm3 "
           f"(~{mesh.volume / 1000 * 1.24:.1f} g PLA solid), watertight {'yes' if mesh.is_watertight else 'NO'}, "
           f"bodies {mesh.body_count}")
    if solids != mesh.body_count:
        msg += f" (build123d solids: {solids})"
    print(msg)
    if not mesh.is_watertight:
        print(f"  WARNING {name}: STL not watertight after cleanup; check with tools/render.py")
    return stl
