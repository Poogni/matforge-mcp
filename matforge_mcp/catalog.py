"""Offline index of Material Maker's node library (no Godot needed)."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path


def _desc(data: dict) -> tuple[str, str]:
    sm = data.get("shader_model") or {}
    short = sm.get("shortdesc") or data.get("shortdesc") or ""
    long = sm.get("longdesc") or data.get("longdesc") or ""
    if isinstance(long, list):
        long = "\n".join(long)
    return str(short), str(long)


@lru_cache(maxsize=4)
def load_catalog(project: str) -> dict:
    root = Path(project)
    mmg: dict[str, dict] = {}
    for f in sorted((root / "addons" / "material_maker" / "nodes").glob("*.mmg")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        short, long = _desc(data)
        mmg[f.stem] = {"type": f.stem, "shortdesc": short, "longdesc": long}

    library: list[dict] = []
    for lib in ("base.json",):
        p = root / "material_maker" / "library" / lib
        if not p.exists():
            continue
        for e in json.loads(p.read_text(encoding="utf-8")).get("lib", []):
            item = {k: v for k, v in e.items() if k not in ("icon", "icon_data")}
            t = item.get("type", "")
            short, long = _desc(item)
            if not short and t in mmg:
                short, long = mmg[t]["shortdesc"], mmg[t]["longdesc"]
            library.append({
                "library_item": item.get("tree_item", ""),
                "display_name": item.get("display_name", ""),
                "type": t,
                "shortdesc": short,
                "longdesc": long,
                "data": item,
            })
    examples = sorted(str(p) for p in (root / "material_maker" / "examples").glob("*.ptex"))
    return {"mmg": mmg, "library": library, "examples": examples}


def search(project: str, query: str, limit: int = 25) -> list[dict]:
    cat = load_catalog(project)
    words = [w for w in query.lower().split() if w]
    scored = []
    seen_types = set()
    for e in cat["library"]:
        hay_name = f"{e['library_item']} {e['display_name']} {e['type']}".lower()
        hay_desc = f"{e['shortdesc']} {e['longdesc']}".lower()
        if words and not all(w in hay_name or w in hay_desc for w in words):
            continue
        score = sum(3 if w in hay_name else 1 for w in words)
        scored.append((score, e))
        seen_types.add(e["type"])
    # Node types that are not in the library tree (still usable with add_node type=...)
    for t, e in cat["mmg"].items():
        if t in seen_types:
            continue
        hay = f"{t} {e['shortdesc']} {e['longdesc']}".lower()
        if words and not all(w in hay for w in words):
            continue
        score = sum(2 if w in t else 1 for w in words) - 0.5
        scored.append((score, {"library_item": "", "display_name": t, "type": t,
                               "shortdesc": e["shortdesc"], "longdesc": e["longdesc"]}))
    scored.sort(key=lambda x: -x[0])
    out = []
    for _, e in scored[:limit]:
        r = {"type": e["type"] or None, "library_item": e["library_item"] or None,
             "name": e["display_name"], "description": e["shortdesc"]}
        if e["longdesc"] and e["longdesc"] != e["shortdesc"]:
            r["details"] = e["longdesc"][:240]
        out.append({k: v for k, v in r.items() if v})
    return out


def library_data(project: str, library_item: str) -> dict | None:
    li = library_item.strip().lower()
    for e in load_catalog(project)["library"]:
        if e["library_item"].lower() == li:
            return json.loads(json.dumps(e["data"]))
    return None


def categories(project: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for e in load_catalog(project)["library"]:
        top = e["library_item"].split("/")[0]
        out[top] = out.get(top, 0) + 1
    return out


# Pitfalls found in real use, returned with describe_node_type / add_node. Keyed by node type.
NODE_NOTES: dict[str, list[str]] = {
    "tiler": [
        "Connect the tile shape to the 'in' input. Unconnected, the main output is flat black and "
        "the instance outputs only show random grey per-tile values.",
    ],
    "bricks3": [
        "mortar, bevel and round are fractions of the ROW HEIGHT (1/rows), not of each brick. With "
        "rows=1 a mortar of 0.1 is 10% of the whole texture on each side, so narrow bricks shrink to "
        "slivers or vanish (black output). For 1-2 rows use small values (mortar ~0.01-0.03) or the "
        "'bricks' node, which scales by brick size.",
    ],
}


def node_notes(node_type: str) -> list[str]:
    return [n for n in NODE_NOTES.get(node_type, []) if n]
