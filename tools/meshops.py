"""Mesh helpers for imported parts (STL / 3MF from MakerWorld, Printables, Bambu Studio).

    from meshops import read_3mf_parts, free_bands, remove_slab, boolean

read_3mf_parts(path)            parts of a 3MF placed by their component transforms, with
                                names, extruder and Bambu text objects (text, font, size, depth)
free_bands(mesh, axis, lo, hi)  vertex-free intervals along an axis: where a mesh can be cut
remove_slab(mesh, axis, lo, hi) shorten a mesh by deleting a vertex-free slab (resize a case
                                without touching its hinges or latches)
boolean(op, a, b, ...)          union / difference / intersection via manifold (seconds, robust)

Bambu Studio / MakerWorld 3MFs keep their meshes in 3D/Objects/object_N.model, referenced by
<component p:path=...> from 3D/3dmodel.model; trimesh's own loader merges every object of that
file into each component, so render/measure use read_3mf_parts instead. Transforms are
row-vector 3x4 (12 numbers): M[:3,:3] = first 9 reshaped (3,3) transposed, M[:3,3] = last 3.
Part metadata (name, extruder, text_info) is in Metadata/model_settings.config, parts listed in
component order.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np
import trimesh

NS = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"
PATH_ATTR = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}path"


def _matrix(s: str | None) -> np.ndarray:
    M = np.eye(4)
    if s:
        t = [float(v) for v in s.split()]
        M[:3, :3] = np.array(t[:9]).reshape(3, 3).T
        M[:3, 3] = t[9:]
    return M


def _mesh(obj) -> trimesh.Trimesh:
    m = obj.find(f"{NS}mesh")
    V = np.array([[float(v.get(k)) for k in "xyz"] for v in m.iter(f"{NS}vertex")])
    F = np.array([[int(f.get(k)) for k in ("v1", "v2", "v3")] for f in m.iter(f"{NS}triangle")])
    return trimesh.Trimesh(V, F, process=False)


def _settings(z: zipfile.ZipFile) -> dict:
    """{object id: [part metadata dicts in component order]} from Bambu's model_settings."""
    try:
        root = ET.fromstring(z.read("Metadata/model_settings.config"))
    except KeyError:
        return {}
    out = {}
    for o in root.iter("object"):
        obj_ex = next((m.get("value") for m in o.findall("metadata") if m.get("key") == "extruder"), None)
        parts = []
        for p in o.findall("part"):
            md = {m.get("key"): m.get("value") for m in p.findall("metadata") if m.get("key")}
            ti = p.find("text_info")
            parts.append({
                "name": md.get("name"),
                "extruder": int(md.get("extruder") or obj_ex or 1),
                "subtype": p.get("subtype"),
                "text": dict(ti.attrib) if ti is not None else None,
            })
        out[o.get("id")] = parts
    return out


def read_3mf_parts(path, apply_build: bool = False) -> list[dict]:
    """Every part of every object in a 3MF as {"object", "name", "mesh", "extruder", "text"}.
    Meshes are placed by their component transforms (the object's own frame); with
    apply_build also by the build item transform (plate position, one entry per item)."""
    path = Path(path)
    with zipfile.ZipFile(path) as z:
        files: dict[str, ET.Element] = {}

        def model(name: str) -> ET.Element:
            name = name.lstrip("/")
            if name not in files:
                files[name] = ET.fromstring(z.read(name))
            return files[name]

        root = model("3D/3dmodel.model")
        settings = _settings(z)
        objects = {o.get("id"): o for o in root.iter(f"{NS}object")}

        def expand(obj, file: str, M: np.ndarray):
            """Yield (mesh, transform) for an object: inline mesh or its components."""
            if obj.find(f"{NS}mesh") is not None:
                yield _mesh(obj), M
                return
            for c in obj.iter(f"{NS}component"):
                sub_file = c.get(PATH_ATTR) or file
                sub = next(o for o in model(sub_file).iter(f"{NS}object") if o.get("id") == c.get("objectid"))
                yield from expand(sub, sub_file, M @ _matrix(c.get("transform")))

        items = [(i.get("objectid"), _matrix(i.get("transform")))
                 for i in root.iter(f"{NS}item")] if apply_build else [(k, np.eye(4)) for k in objects]
        parts = []
        for oid, B in items:
            meta = settings.get(oid, [])
            for k, (mesh, M) in enumerate(expand(objects[oid], "3D/3dmodel.model", np.eye(4))):
                mesh = mesh.copy()
                mesh.apply_transform(B @ M)
                md = meta[k] if k < len(meta) else {}
                name = md.get("name") or objects[oid].get("name") or f"object{oid}_part{k + 1}"
                parts.append({"object": oid, "name": name, "mesh": mesh,
                              "extruder": md.get("extruder"), "text": md.get("text")})
    return parts


def is_bambu_3mf(path) -> bool:
    with zipfile.ZipFile(path) as z:
        return any(re.match(r"3D/Objects/.+\.model$", n) for n in z.namelist())


def free_bands(mesh: trimesh.Trimesh, axis: int, lo: float, hi: float, min_width: float = 0.0):
    """Vertex-free intervals (a, b) of the mesh along axis within [lo, hi], widest first.
    Only long, straight (prismatic) triangles cross such a band, so the mesh can be cut or
    stretched there without distorting any feature."""
    c = np.unique(np.round(mesh.vertices[:, axis], 4))
    c = np.concatenate([[lo], c[(c > lo) & (c < hi)], [hi]])
    gaps = [(a, b) for a, b in zip(c[:-1], c[1:]) if b - a > min_width]
    return sorted(gaps, key=lambda g: g[0] - g[1])


def remove_slab(mesh: trimesh.Trimesh, axis: int, lo: float, hi: float, move: str) -> trimesh.Trimesh:
    """Shorten a mesh by hi - lo along axis by sliding everything beyond the slab [lo, hi]
    onto its far edge (move='below': vertices < lo go up; 'above': vertices > hi go down).
    The slab must hold no vertices (see free_bands), so the mesh stays valid and watertight.
    The opposite (stretching) works the same way with a negative width."""
    v = mesh.vertices.copy()
    c = v[:, axis]
    inside = (c >= lo) & (c <= hi)
    assert not inside.any(), f"{inside.sum()} vertices in the slab {lo:.2f}..{hi:.2f}"
    if move == "below":
        v[c < lo, axis] += hi - lo
    else:
        v[c > hi, axis] -= hi - lo
    out = trimesh.Trimesh(v, mesh.faces, process=False)
    assert out.is_watertight == mesh.is_watertight and out.is_winding_consistent
    return out


def boolean(op: str, *meshes: trimesh.Trimesh) -> trimesh.Trimesh:
    """op: union | difference | intersection, via manifold3d (fast and robust on STLs)."""
    fn = {"union": trimesh.boolean.union, "difference": trimesh.boolean.difference,
          "intersection": trimesh.boolean.intersection}[op]
    return fn(list(meshes), engine="manifold")
