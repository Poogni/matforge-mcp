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

from . import catalog, unity_export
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
    return _fmt(catalog.search(project, query, limit))


@mcp.tool()
def describe_node_type(type: str | None = None, library_item: str | None = None) -> str:
    """Show a node type's inputs, outputs and parameters (with ranges, defaults, enum options)."""
    data = _node_data(type, library_item)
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


def _node_data(type: str | None, library_item: str | None) -> dict:
    if library_item:
        data = catalog.library_data(_project(), library_item)
        if data is None:
            raise ToolError(f"no library item '{library_item}' (use search_nodes)")
        for k in ("tree_item", "display_name"):
            data.pop(k, None)
        return data
    if type:
        return {"type": type}
    raise ToolError("give type or library_item")


# ------------------------------------------------------------------ graphs

@mcp.tool()
def new_material(size_power: int = 11) -> str:
    """Create a new empty material graph containing a 'Material' output node.

    size_power: default texture size as a power of two (11 = 2048px). Returns graph_id."""
    return _fmt(_call("new_material", size=size_power))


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
             position: list[float] | None = None, seed: float | None = None) -> str:
    """Add a node to a graph, by `type` (e.g. "bricks", "perlin", "colorize", "normal_map", "blend")
    or by `library_item` path from search_nodes (presets and composite nodes).

    parameters: optional initial values, e.g. {"rows": 8, "color": "#aa5533"}.
    Returns the node's actual name plus its ports and parameters."""
    data = _node_data(type, library_item)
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
