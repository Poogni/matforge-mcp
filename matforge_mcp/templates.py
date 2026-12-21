"""Reusable node templates: sub-graphs and custom shader nodes saved as JSON.

A template is one Material Maker node (usually a `graph` node holding a whole sub-graph, or a
`shader` node with its own GLSL) plus a short description of its ports and parameters. Templates
are harvested from .ptex files (yours, or ones downloaded from the Material Maker website) and can
then be dropped into any graph with one call, like a node from the built-in library.

Templates live in MM_TEMPLATE_DIR (default ~/.matforge-mcp/templates), one <slug>.json each, plus
any bundled ones in matforge_mcp/templates/.
"""

from __future__ import annotations

import collections
import hashlib
import json
import os
import re
from pathlib import Path

BUNDLED_DIR = Path(__file__).parent / "templates"


def user_dir() -> Path:
    d = Path(os.environ.get("MM_TEMPLATE_DIR") or (Path.home() / ".matforge-mcp" / "templates"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    return s or "template"


def _dirs() -> list[Path]:
    return [user_dir(), BUNDLED_DIR]


def _load_all() -> dict[str, dict]:
    out: dict[str, dict] = {}
    for d in reversed(_dirs()):  # user templates override bundled ones
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.json")):
            try:
                t = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(t, dict) and isinstance(t.get("node"), dict):
                t["_file"] = str(f)
                out[f.stem] = t
    return out


def get(name: str) -> dict | None:
    all_t = _load_all()
    key = slug(name)
    if key in all_t:
        return all_t[key]
    for k, t in all_t.items():
        if slug(t.get("name", "")) == key:
            return t
    return None


def summary(t: dict, key: str | None = None) -> dict:
    r = {"template": key or slug(t.get("name", "")), "name": t.get("name"), "kind": t.get("kind")}
    for k in ("category", "description", "inputs", "outputs", "parameters", "uses", "sources"):
        if t.get(k):
            r[k] = t[k]
    return r


def search(query: str = "", limit: int = 100) -> list[dict]:
    words = [w for w in query.lower().split() if w]
    rows = []
    for key, t in _load_all().items():
        hay = " ".join([key, str(t.get("name", "")), str(t.get("category", "")), str(t.get("description", "")),
                        " ".join(p.get("label", "") for p in t.get("parameters", []))]).lower()
        if words and not all(w in hay for w in words):
            continue
        rows.append((-(t.get("uses") or 0), key, t))
    rows.sort(key=lambda r: (r[0], r[1]))
    return [summary(t, key) for _, key, t in rows[:limit]]


# ------------------------------------------------------------------ describing a node

def _ports_from_ios(node: dict, which: str) -> list[dict]:
    for n in node.get("nodes", []):
        if n.get("type") == "ios" and n.get("name") == which:
            return [{"name": p.get("name", str(i)), "type": p.get("type", "")} for i, p in enumerate(n.get("ports", []))]
    return []


def describe_node(node: dict) -> dict:
    """Ports and parameters of a graph or shader node, from its JSON alone."""
    if node.get("type") == "graph":
        params = []
        for n in node.get("nodes", []):
            if n.get("type") == "remote":
                for i, w in enumerate(n.get("widgets", [])):
                    params.append({"name": w.get("name", f"param{i}"), "label": str(w.get("label", "")).strip().rstrip(":"),
                                   "type": w.get("type", "")})
        values = node.get("parameters", {})
        for p in params:
            if p["name"] in values:
                p["default"] = values[p["name"]]
        return {"kind": "graph", "inputs": _ports_from_ios(node, "gen_inputs"),
                "outputs": _ports_from_ios(node, "gen_outputs"), "parameters": params,
                "description": node.get("shortdesc") or node.get("longdesc") or ""}
    sm = node.get("shader_model") or {}
    params = [{"name": p.get("name"), "label": str(p.get("label", "")).strip().rstrip(":"), "type": p.get("type", ""),
               **({"min": p["min"], "max": p["max"]} if "min" in p and "max" in p else {})}
              for p in sm.get("parameters", [])]
    values = node.get("parameters", {})
    for p in params:
        if p["name"] in values:
            p["default"] = values[p["name"]]
    return {"kind": "shader",
            "inputs": [{"name": p.get("name"), "type": p.get("type")} for p in sm.get("inputs", [])],
            "outputs": [{"name": p.get("shortdesc") or p.get("name") or str(i), "type": p.get("type")}
                        for i, p in enumerate(sm.get("outputs", []))],
            "parameters": params,
            "description": sm.get("shortdesc") or sm.get("longdesc") or ""}


def node_name(node: dict) -> str:
    if node.get("type") == "graph":
        return str(node.get("label") or "")
    if node.get("type") == "shader":
        return str((node.get("shader_model") or {}).get("name") or "").strip()
    return ""


def _clean(node: dict) -> dict:
    n = json.loads(json.dumps(node))
    for k in ("name", "node_position", "export_paths"):
        n.pop(k, None)
    n["seed_locked"] = bool(n.get("seed_locked", False))
    return n


def _fingerprint(node: dict) -> str:
    """Content hash that ignores layout, names and parameter values (so tweaked copies match)."""
    def strip(o):
        if isinstance(o, dict):
            return {k: strip(v) for k, v in o.items() if k not in ("node_position", "name", "parameters", "seed", "seed_int", "seed_locked", "size")}
        if isinstance(o, list):
            return [strip(x) for x in o]
        return o
    return hashlib.sha1(json.dumps(strip(node), sort_keys=True).encode()).hexdigest()[:12]


# ------------------------------------------------------------------ harvesting

def _walk(nodes: list, depth: int = 0):
    for n in nodes:
        if n.get("type") in ("graph", "shader") and node_name(n):
            yield n, depth
        if n.get("type") == "graph":
            yield from _walk(n.get("nodes", []), depth + 1)


def harvest(path: str, overwrite: bool = False, min_uses: int = 1, names: list[str] | None = None) -> dict:
    """Collect every named sub-graph and custom shader node from a .ptex file or a folder of them.

    The most common variant of each name is kept (copies whose structure differs only in
    parameter values count as the same variant)."""
    p = Path(path)
    files = sorted(p.glob("**/*.ptex")) if p.is_dir() else [p]
    found: dict[str, dict] = {}
    for f in files:
        try:
            g = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for node, depth in _walk(g.get("nodes", [])):
            name = node_name(node)
            if names and slug(name) not in {slug(x) for x in names}:
                continue
            e = found.setdefault(slug(name), {"name": name, "variants": collections.Counter(), "nodes": {},
                                               "files": collections.Counter(), "top": 0})
            fp = _fingerprint(node)
            e["variants"][fp] += 1
            e["nodes"].setdefault(fp, node)
            e["files"][f.name] += 1
            e["top"] += depth == 0
    saved, skipped = [], []
    out_dir = user_dir()
    for key, e in sorted(found.items()):
        uses = sum(e["variants"].values())
        if uses < min_uses:
            continue
        fp, _ = e["variants"].most_common(1)[0]
        node = _clean(e["nodes"][fp])
        target = out_dir / f"{key}.json"
        if target.exists() and not overwrite:
            skipped.append(key)
            continue
        d = describe_node(node)
        t = {"name": e["name"], "kind": d["kind"], "description": d["description"],
             "inputs": d["inputs"], "outputs": d["outputs"], "parameters": d["parameters"],
             "uses": uses, "variants": len(e["variants"]),
             "sources": [n for n, _ in e["files"].most_common(5)], "node": node}
        target.write_text(json.dumps(t, indent=1), encoding="utf-8")
        saved.append({"template": key, "uses": uses, "variants": len(e["variants"]), "kind": d["kind"]})
    saved.sort(key=lambda r: -r["uses"])
    return {"dir": str(out_dir), "files_scanned": len(files), "saved": saved,
            "skipped_existing": skipped,
            "hint": "list_templates to browse, add_template to use one" + (
                "; pass overwrite=true to replace existing ones" if skipped else "")}


def save(node: dict, name: str, description: str = "", category: str = "") -> dict:
    node = _clean(node)
    if node.get("type") == "graph":
        node["label"] = name
    d = describe_node(node)
    t = {"name": name, "kind": d["kind"], "category": category, "description": description or d["description"],
         "inputs": d["inputs"], "outputs": d["outputs"], "parameters": d["parameters"], "node": node}
    target = user_dir() / f"{slug(name)}.json"
    target.write_text(json.dumps(t, indent=1), encoding="utf-8")
    return {"saved": str(target), **summary(t, slug(name))}


def node_data(name: str) -> dict | None:
    t = get(name)
    if t is None:
        return None
    return json.loads(json.dumps(t["node"]))
