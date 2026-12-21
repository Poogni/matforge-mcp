"""MCP server exposing Material Maker's procedural material engine as tools."""

from __future__ import annotations

import atexit
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

try:  # mcp >= 2
    from mcp.server.mcpserver import Image, MCPServer as FastMCP
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP, Image
    from mcp.server.fastmcp.exceptions import ToolError

from . import catalog, templates, unity_export
from .bridge_client import Bridge, BridgeError, find_godot, find_project, import_project, install_bridge, log

INSTRUCTIONS = """\
Material Maker (procedural PBR materials) driven without its UI.

Workflow: new_material (or load_material on a .ptex / one of list_examples) -> search_nodes ->
describe_node_type -> add_node -> connect_nodes (into the 'Material' node's inputs: albedo, metallic,
roughness, emission, normal, ao, depth, opacity, sss) -> set_parameters -> render_node to inspect any
node output -> preview_material to see the lit result -> export_material for the game engine ->
save_material to keep the editable .ptex (openable in the Material Maker app).

Ports may be given by index or by name. Colors accept '#rrggbb' hex. Enum parameters accept the
option name. Float parameters also accept expressions. Graphs live in memory in the bridge process:
save them to keep them (every change is also autosaved, and graphs are restored if the engine
restarts). Greyscale heights usually need a 'normal_map' node before the normal input.

render_node reports pixel stats and warns when an output is a flat colour: check the warning, it
usually means a required input is unconnected or a parameter is out of a useful range. Read the
`notes` that describe_node_type / add_node return for node-specific pitfalls.

Speed and reuse: build_graph adds many nodes and links in one call. Templates (list_templates,
add_template, harvest_templates, save_template) are reusable sub-graphs and custom shader nodes
harvested from existing .ptex files; their parameters can be set by label. render_showcase gives a
displaced 3/4 tile + sphere + flat albedo presentation render (real displacement, not parallax).
"""

mcp = FastMCP("matforge", instructions=INSTRUCTIONS)
bridge = Bridge()
atexit.register(bridge.close)


def _call(method: str, timeout: float | None = None, **params) -> Any:
    try:
        return bridge.call(method, timeout=timeout, **{k: v for k, v in params.items() if v is not None})
    except BridgeError as e:
        raise ToolError(str(e)) from None


def _project() -> str:
    return str(find_project())


def _fmt(obj: Any) -> str:
    return json.dumps(obj, indent=1, ensure_ascii=False)


# ------------------------------------------------------------------ discovery

@mcp.tool()
def mm_status() -> str:
    """Start the Material Maker engine if needed and report versions, GPU, open graphs and the
    autosave folder."""
    r = _call("ping", timeout=180)
    r["autosave_dir"] = str(bridge.autosave_dir)
    if bridge.last_restore and bridge.last_restore.get("restored"):
        r["restored_from_autosave"] = bridge.last_restore["restored"]
    return _fmt(r)


@mcp.tool()
def restart_engine() -> str:
    """Kill and restart the Material Maker engine, e.g. when a long render seems stuck. Open
    graphs are restored from autosave with the same graph_ids."""
    try:
        return _fmt(bridge.restart())
    except BridgeError as e:
        raise ToolError(str(e)) from None


@mcp.tool()
def search_nodes(query: str = "", limit: int = 25) -> str:
    """Search Material Maker's node library (patterns, noises, filters, transforms, SDF, etc.).

    query: words to match in node names/descriptions, e.g. "brick", "voronoi", "blur", "normal".
    Empty query lists library categories. Results give `type` and/or `library_item`; pass either to
    add_node / describe_node_type."""
    project = _project()
    if not query.strip():
        return _fmt({"categories": catalog.categories(project),
                     "hint": "search with words like 'noise', 'tiles', 'warp', 'gradient'"})
    rows = catalog.search(project, query, limit)
    tpl = templates.search(query, 8)
    if tpl:
        rows = [{"template": t["template"], "name": t["name"], "description": t.get("description") or
                 f"saved {t.get('kind')} template, used {t.get('uses', 0)}x"} for t in tpl] + rows
    return _fmt(rows[:limit + len(tpl)])


@mcp.tool()
def describe_node_type(type: str | None = None, library_item: str | None = None,
                       template: str | None = None) -> str:
    """Show a node type's inputs, outputs and parameters (with ranges, defaults, enum options).
    Works for a `type`, a `library_item` or a saved `template`."""
    data = _node_data(type, library_item, template)
    return _fmt(_with_notes(_call("describe_node_type", data=data)))


@mcp.tool()
def list_examples() -> str:
    """List the example .ptex materials bundled with Material Maker (good starting points)."""
    return _fmt(catalog.load_catalog(_project())["examples"])


def _with_notes(result: Any) -> Any:
    if isinstance(result, dict):
        notes = catalog.node_notes(str(result.get("type", "")))
        if notes:
            result["notes"] = notes
    return result


def _node_data(type: str | None, library_item: str | None, template: str | None = None) -> dict:
    if template:
        data = templates.node_data(template)
        if data is None:
            raise ToolError(f"no template '{template}' (use list_templates, or harvest_templates "
                            "from .ptex files first)")
        return data
    if library_item:
        data = catalog.library_data(_project(), library_item)
        if data is None:
            raise ToolError(f"no library item '{library_item}' (use search_nodes)")
        for k in ("tree_item", "display_name"):
            data.pop(k, None)
        return data
    if type:
        return {"type": type}
    raise ToolError("give type, library_item or template")


# ------------------------------------------------------------------ graphs

@mcp.tool()
def new_material(size_power: int = 11, material_type: str = "material") -> str:
    """Create a new empty material graph containing a 'Material' output node.

    size_power: default texture size as a power of two (11 = 2048px). Returns graph_id.
    material_type: "material" (Static PBR) or "material_tesselated" (Static PBR with
    displacement: same inputs, the depth map drives real tessellation in the Material Maker app;
    the usual choice for stylized, chunky materials)."""
    return _fmt(_call("new_material", size=size_power, material_type=material_type))


@mcp.tool()
def load_material(path: str) -> str:
    """Open an existing .ptex material file. Returns graph_id and its nodes."""
    return _fmt(_call("load_material", path=str(Path(path).resolve())))


@mcp.tool()
def save_material(graph_id: str, path: str | None = None, auto_layout: bool = True) -> str:
    """Save the graph as an editable .ptex file (opens in the Material Maker app).

    auto_layout tidies node positions first so the graph is readable in the editor."""
    return _fmt(_call("save_material", graph_id=graph_id,
                      path=str(Path(path).resolve()) if path else None, auto_layout=auto_layout))


@mcp.tool()
def list_graphs() -> str:
    """List graphs currently open in the engine."""
    return _fmt(_call("list_graphs"))


@mcp.tool()
def close_graph(graph_id: str) -> str:
    """Close an open graph (unsaved changes are lost)."""
    return _fmt(_call("close_graph", graph_id=graph_id))


@mcp.tool()
def get_graph(graph_id: str, details: bool = False) -> str:
    """Show the graph: nodes with parameters, inputs (and what feeds them), outputs, connections.

    details=True adds parameter ranges/options and descriptions."""
    return _fmt(_call("get_graph", graph_id=graph_id, details=details))


@mcp.tool()
def get_node(graph_id: str, node: str) -> str:
    """Show one node in detail: parameters with ranges/options, inputs, outputs."""
    return _fmt(_call("get_node", graph_id=graph_id, node=node))


@mcp.tool()
def add_node(graph_id: str, type: str | None = None, library_item: str | None = None,
             name: str | None = None, parameters: dict | None = None,
             position: list[float] | None = None, seed: float | None = None,
             template: str | None = None) -> str:
    """Add a node to a graph, by `type` (e.g. "bricks", "perlin", "colorize", "normal_map", "blend"),
    by `library_item` path from search_nodes (presets and composite nodes), or by `template` name
    from list_templates (saved sub-graphs and custom shader nodes).

    parameters: optional initial values, e.g. {"rows": 8, "color": "#aa5533"}. Sub-graph
    parameters can be given by label too, e.g. {"Cavity Radius": 0.2} for param3.
    Returns the node's actual name plus its ports and parameters."""
    data = _node_data(type, library_item, template)
    if template and not name:
        name = templates.slug(template)
    return _fmt(_with_notes(_call("add_node", graph_id=graph_id, data=data, name=name,
                                  parameters=parameters, position=position, seed=seed)))


@mcp.tool()
def remove_node(graph_id: str, node: str) -> str:
    """Delete a node and its connections."""
    return _fmt(_call("remove_node", graph_id=graph_id, node=node))


@mcp.tool()
def connect_nodes(graph_id: str, from_node: str, to_node: str,
                  from_port: int | str = 0, to_port: int | str = 0) -> str:
    """Connect an output of one node to an input of another (replaces any existing link into
    that input). Ports by index or name, e.g. to_node="Material", to_port="albedo"."""
    return _fmt(_call("connect", graph_id=graph_id, **{"from": from_node, "to": to_node},
                      from_port=from_port, to_port=to_port))


@mcp.tool()
def disconnect_input(graph_id: str, node: str, port: int | str) -> str:
    """Remove whatever is connected to the given input of a node."""
    return _fmt(_call("disconnect", graph_id=graph_id, to=node, to_port=port))


@mcp.tool()
def set_parameters(graph_id: str, node: str, parameters: dict, seed: float | None = None) -> str:
    """Set one or more parameters on a node, e.g. {"scale_x": 8, "color": "#334455"}.

    Gradients: {"interpolation": "linear", "points": [{"pos": 0, "color": "#000000"},
    {"pos": 1, "color": "#ffffff"}]}. interpolation is constant (stepped), linear, smooth or cubic.
    With constant, each point's pos is the LEFT EDGE of its colour band: [{0,A},{0.3,B},{0.7,C}]
    gives A on 0-0.3, B on 0.3-0.7, C on 0.7-1. Gradient values are reported in this same form.
    seed (0..1) locks the node's random seed."""
    return _fmt(_call("set_parameters", graph_id=graph_id, node=node, parameters=parameters, seed=seed))


@mcp.tool()
def undo(graph_id: str) -> str:
    """Undo the last change made to the graph through these tools."""
    return _fmt(_call("undo", graph_id=graph_id))


@mcp.tool()
def auto_layout(graph_id: str) -> str:
    """Re-arrange node positions left-to-right by data flow (for readability in the editor)."""
    return _fmt(_call("auto_layout", graph_id=graph_id))


@mcp.tool()
def get_graph_json(graph_id: str) -> str:
    """Return the raw Material Maker graph (.ptex JSON) for bulk inspection or editing."""
    return json.dumps(_call("get_graph_data", graph_id=graph_id))


@mcp.tool()
def set_graph_json(data: dict, graph_id: str | None = None) -> str:
    """Replace a graph with raw .ptex JSON (or create a new graph when graph_id is omitted)."""
    return _fmt(_call("set_graph_data", data=data, graph_id=graph_id))


# ------------------------------------------------------------------ batch building

def _parse_endpoint(spec: Any, default_port: int | str = 0) -> tuple[str, int | str]:
    if isinstance(spec, (list, tuple)):
        return str(spec[0]), (spec[1] if len(spec) > 1 else default_port)
    s = str(spec).strip()
    if ":" in s:
        node, port = s.rsplit(":", 1)
        port = port.strip()
        return node.strip(), int(port) if port.lstrip("-").isdigit() else port
    return s, default_port


@mcp.tool()
def build_graph(graph_id: str, nodes: list[dict] | None = None,
                connections: list[Any] | None = None, stop_on_error: bool = False) -> str:
    """Add many nodes and links in ONE call (much faster than add_node/connect_nodes one by one).

    nodes: [{"id": "height", "type": "fbm2", "parameters": {...}, "seed": 0.3},
            {"id": "mock", "template": "mockup", "parameters": {"Cavity Radius": 0.2}},
            {"id": "pal", "library_item": "Filter/Colorize", ...}]
      `id` is your alias for the node (the actual node name is returned; ids are also tried as
      names). Each entry takes the same keys as add_node: type | library_item | template,
      parameters, seed, position, name.
    connections: ["height:0 -> mock:0", "mock:Normal -> Material:normal",
                  ["pal", 0, "Material", "albedo"]]
      Endpoints are "<id or node name>:<port index or name>". Existing nodes such as "Material"
      can be used directly.
    Errors are collected and returned (the rest still runs) unless stop_on_error is true."""
    alias: dict[str, str] = {}
    created, errors, linked = [], [], []
    for i, spec in enumerate(nodes or []):
        spec = dict(spec)
        nid = str(spec.pop("id", "") or spec.get("name") or f"n{i}")
        try:
            data = _node_data(spec.get("type"), spec.get("library_item"), spec.get("template"))
            name = spec.get("name") or (templates.slug(spec["template"]) if spec.get("template") else None)
            r = _call("add_node", graph_id=graph_id, data=data, name=name or nid,
                      parameters=spec.get("parameters"), position=spec.get("position"),
                      seed=spec.get("seed"), details=False)
            alias[nid] = r["name"]
            created.append(f"{nid}={r['name']}" if nid != r["name"] else r["name"])
        except ToolError as e:
            errors.append(f"node '{nid}': {e}")
            if stop_on_error:
                break
    if not (errors and stop_on_error):
        for c in connections or []:
            try:
                if isinstance(c, dict):
                    src, sp = _parse_endpoint(c.get("from"), c.get("from_port", 0))
                    dst, dp = _parse_endpoint(c.get("to"), c.get("to_port", 0))
                elif isinstance(c, (list, tuple)) and len(c) == 4:
                    src, sp, dst, dp = str(c[0]), c[1], str(c[2]), c[3]
                else:
                    a, b = str(c).split("->")
                    src, sp = _parse_endpoint(a)
                    dst, dp = _parse_endpoint(b)
                src, dst = alias.get(src, src), alias.get(dst, dst)
                _call("connect", graph_id=graph_id, **{"from": src, "to": dst}, from_port=sp, to_port=dp)
                linked.append(f"{src}:{sp}->{dst}:{dp}")
            except (ToolError, ValueError) as e:
                errors.append(f"connection {c!r}: {e}")
                if stop_on_error:
                    break
    out: dict[str, Any] = {"nodes": alias, "created": len(created), "connected": len(linked)}
    if errors:
        out["errors"] = errors
    return _fmt(out)


# ------------------------------------------------------------------ templates (sub-graphs)

@mcp.tool()
def list_templates(query: str = "", limit: int = 100) -> str:
    """List saved node templates: whole sub-graphs (e.g. a height->normal/AO/depth 'Mockup', HBAO,
    grunge generators, blurs) and custom GLSL shader nodes (e.g. a Kuwahara painterly filter).
    Shows ports and parameters (with labels). Most-used first. Use add_template / add_node
    template=... to drop one into a graph."""
    rows = templates.search(query, limit)
    if not rows:
        return _fmt({"templates": [], "dir": str(templates.user_dir()),
                     "hint": "no templates yet: harvest_templates('<folder of .ptex files>') collects "
                             "the sub-graphs and custom shaders used in existing materials"})
    return _fmt(rows)


@mcp.tool()
def add_template(graph_id: str, template: str, name: str | None = None,
                 parameters: dict | None = None, position: list[float] | None = None,
                 seed: float | None = None) -> str:
    """Add a saved template (sub-graph or custom shader node) to a graph. Same as
    add_node(template=...). parameters may use labels, e.g. {"Roughness": 0.7}."""
    data = _node_data(None, None, template)
    return _fmt(_call("add_node", graph_id=graph_id, data=data, name=name or templates.slug(template),
                      parameters=parameters, position=position, seed=seed))


@mcp.tool()
def harvest_templates(path: str, overwrite: bool = False, min_uses: int = 1,
                      names: list[str] | None = None) -> str:
    """Collect the reusable sub-graphs (graph nodes with a label) and custom shader nodes from a
    .ptex file or a folder of .ptex files into the template library. The most common variant of
    each is kept. names: only harvest these (e.g. ["Mockup", "HBAO"])."""
    return _fmt(templates.harvest(str(Path(path).resolve()), overwrite=overwrite,
                                  min_uses=min_uses, names=names))


@mcp.tool()
def save_template(graph_id: str, node: str, template_name: str, description: str = "",
                  category: str = "") -> str:
    """Save one node of a graph (typically a 'graph' sub-graph node or a custom 'shader' node) as a
    reusable template under template_name."""
    data = _call("get_graph_data", graph_id=graph_id)
    for n in data.get("nodes", []):
        if n.get("name") == node:
            return _fmt(templates.save(n, template_name, description, category))
    raise ToolError(f"no node named '{node}' in {graph_id}")


# ------------------------------------------------------------------ rendering / export

@mcp.tool()
def render_node(graph_id: str, node: str, output: int | str = 0, size: int = 512,
                path: str | None = None) -> list:
    """Render one node output to a PNG and show it. Use it to check each step of the graph.

    The result includes pixel `stats` (min/max/mean) and a `warning` when the output is a flat
    colour, which usually means a missing input or a parameter out of a useful range.
    path: optional destination; by default a temp file."""
    r = _call("render_node", graph_id=graph_id, node=node, output=output, size=size,
              path=str(Path(path).resolve()) if path else None)
    return [_fmt(_with_notes(r) if r.get("warning") else r), Image(path=r["path"])]


@mcp.tool()
def preview_material(graph_id: str, mesh: str = "sphere", size: int = 512,
                     texture_size: int = 512, uv_scale: float = 1.0,
                     path: str | None = None) -> list:
    """Render the full PBR material lit on a mesh (sphere, cube, plane, cylinder) and a strip of
    the channel maps (albedo, orm, normal, ...). This is the main way to judge the material."""
    r = _call("preview_material", graph_id=graph_id, mesh=mesh, size=size,
              texture_size=texture_size, uv_scale=uv_scale,
              path=str(Path(path).resolve()) if path else None)
    out: list = [_fmt(r), Image(path=r["path"])]
    if r.get("channel_sheet"):
        out.append(Image(path=r["channel_sheet"]))
    return out


@mcp.tool()
def render_showcase(graph_id: str, path: str | None = None, size: int = 640,
                    texture_size: int = 1024, tiles: float = 1.0,
                    displacement: float | None = None, panels: list[str] | None = None) -> list:
    """Presentation render with REAL displacement: a tessellated tile at 3/4 view under a raking
    light, a displaced sphere, and the flat albedo, side by side in one image. Use it to judge
    stylized materials whose look depends on chunky relief (bevels, stones, planks), and for
    final renders. preview_material only fakes relief with parallax.

    tiles: texture repeats across the tile (the sphere uses twice as many).
    displacement: world units on a 2-unit tile; default depth_scale * 0.16.
    panels: any of "tile", "sphere", "flat" (default all three, in that order)."""
    r = _call("render_showcase", timeout=None, graph_id=graph_id, size=size,
              texture_size=texture_size, tiles=tiles,
              displacement=displacement, panels=panels,
              path=str(Path(path).resolve()) if path else None)
    return [_fmt(r), Image(path=r["path"])]


@mcp.tool()
def list_export_profiles(graph_id: str) -> str:
    """List export targets (Godot 4, Unity URP/HDRP, Unreal 4/5, Blender, GLTF...)."""
    return _fmt(_call("list_export_profiles", graph_id=graph_id))


@mcp.tool()
def export_material(graph_id: str, output_dir: str, name: str = "material",
                    profile: str = "Godot/Godot 4 Standard", size: int = 0,
                    replace_engine_files: bool = False) -> str:
    """Export texture maps (+ engine material file where the profile has one) into output_dir,
    e.g. straight into your game's assets folder. size: pixels (0 = the material's own size).

    Texture PNGs are always overwritten. Existing engine files (.mat, .tres, .gltf, .meta) are
    kept so edits and Unity GUIDs survive; replace_engine_files=True regenerates them (Unity
    .meta GUIDs are still preserved). Unity profiles are post-processed to fix Material Maker's
    templates: linear colour space for data maps, clean .meta YAML, smoothness = 1 - roughness,
    and keywords only for the maps that exist (see `unity_fixes` in the result)."""
    out_dir = Path(output_dir).resolve()
    if replace_engine_files:
        for ext in (".mat", ".tres", ".gltf"):
            f = out_dir / f"{name}{ext}"
            if f.exists():
                f.unlink()
    r = _call("export_material", graph_id=graph_id, output_dir=str(out_dir), name=name,
              profile=profile, size=size)
    fixes = unity_export.postprocess(profile, str(out_dir), name, r, replace_engine_files)
    if fixes:
        r["unity_fixes"] = fixes
    r.pop("material", None)
    return _fmt(r)


@mcp.tool()
def bridge_log(lines: int = 40) -> str:
    """Show the end of the engine log (shader compile errors, warnings) for troubleshooting."""
    return bridge.tail_log(lines) or "(empty)"


# ------------------------------------------------------------------ entry points

def setup(target: str) -> None:
    """Clone Material Maker into `target`, install the bridge and import the project."""
    t = Path(target).resolve()
    if len(str(t)) > 60:
        log(f"warning: {t} is a long path; Godot on Windows fails on long paths. Prefer e.g. C:\\mm")
    if not (t / "project.godot").exists():
        subprocess.run(["git", "-c", "core.longpaths=true", "clone", "--depth", "1",
                        "https://github.com/RodZill4/material-maker.git", str(t)], check=True)
    os.environ["MM_PROJECT"] = str(t)
    godot = find_godot()
    install_bridge(t)
    import_project(godot, t)
    log(f"done. Use MM_PROJECT={t} and MM_GODOT={godot}")


def main() -> None:
    if len(sys.argv) >= 2 and sys.argv[1] == "setup":
        if len(sys.argv) < 3:
            sys.exit("usage: matforge-mcp setup <dir>")
        setup(sys.argv[2])
        return
    mcp.run()


if __name__ == "__main__":
    main()
