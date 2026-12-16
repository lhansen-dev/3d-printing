"""Resolve Bambu Studio system presets (which use `inherits` chains) into flat
JSON files the BambuStudio CLI can load. Writes to profiles/system/.

Re-run after a Bambu Studio update:  uv run tools/flatten_profiles.py
"""

import json
import sys
from pathlib import Path

BBL = Path("/Applications/BambuStudio.app/Contents/Resources/profiles/BBL")
OUT = Path(__file__).resolve().parent.parent / "profiles" / "system"

# (kind, preset name) pairs we flatten. Add more here as needed.
WANTED = [
    ("machine", "Bambu Lab X2D 0.4 nozzle"),
    ("process", "0.20mm Standard @BBL X2D"),
    ("process", "0.16mm High Quality @BBL X2D"),
    ("process", "0.12mm High Quality @BBL X2D"),
    ("process", "0.24mm Standard @BBL X2D"),
    ("filament", "Bambu PLA Basic @BBL X2D 0.4 nozzle"),
    ("filament", "Bambu Support For PLA @BBL X2D 0.4 nozzle"),
]


def index(kind: str) -> dict[str, Path]:
    idx = {}
    for p in (BBL / kind).glob("*.json"):
        try:
            idx[json.loads(p.read_text())["name"]] = p
        except Exception:
            pass
    return idx


def resolve(name: str, idx: dict[str, Path]) -> dict:
    data = json.loads(idx[name].read_text())
    parent = data.get("inherits")
    merged = resolve(parent, idx) if parent else {}
    # `include` pulls in template files (start/end gcode etc.)
    for inc in data.get("include", []):
        merged.update(resolve(inc, idx))
    merged.update(data)
    return merged


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    idxs = {k: index(k) for k in ("machine", "process", "filament")}
    for kind, name in WANTED:
        if name not in idxs[kind]:
            sys.exit(f"missing {kind} preset: {name}")
        flat = resolve(name, idxs[kind])
        for k in ("inherits", "include", "instantiation"):
            flat.pop(k, None)
        flat["from"] = "system"
        (OUT / f"{name}.json").write_text(json.dumps(flat, indent=2))
        print(f"wrote {kind:8} {name}")


if __name__ == "__main__":
    main()
