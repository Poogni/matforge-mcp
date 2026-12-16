# Architecture

```
┌────────────┐  MCP/stdio  ┌──────────────────────┐  TCP 127.0.0.1, JSON lines  ┌──────────────────────────┐
│ MCP client │ ──────────▶ │ matforge_mcp.server  │ ──────────────────────────▶ │ Godot 4 + Material Maker │
│ (Claude…)  │ ◀────────── │ catalog, tools,      │ ◀────────────────────────── │ project, running         │
└────────────┘             │ process management   │                             │ res://mcp_bridge/bridge  │
                           └──────────────────────┘                             └──────────────────────────┘
```

## Why a bridge scene

Material Maker is a Godot project. Its engine lives in autoloads (`mm_loader`, `mm_renderer`,
`mm_io_types`, ...) and generator classes (`MMGenGraph`, `MMGenShader`, `MMGenMaterial`, ...).
These autoloads start no matter which scene runs. The editor UI is a separate scene
(`main_window.tscn`).

So the bridge is a small scene that runs in place of the UI:

```
godot --path <material-maker> res://mcp_bridge/bridge.tscn -- --port <port>
```

That gives it the whole engine, including node definitions, GLSL generation, compute-shader
rendering and the export templates. It is the same idea as Material Maker's own
`--export-material` command-line mode, kept running as a server.

### Why not `--headless`

Godot's headless mode uses a dummy renderer, and Material Maker renders through
`RenderingDevice` compute shaders on the GPU. The bridge therefore runs a normal Godot window.
The project already makes it 1×1, borderless and transparent, and the bridge moves it
off-screen. On Windows, the server also starts the process with `CREATE_NO_WINDOW`, so no console
window appears.

## Lifecycle

1. On the first tool call, the server:
   - copies `matforge_mcp/bridge/*` into `<MM_PROJECT>/mcp_bridge/` (only when changed),
   - runs the one-time `--import` if the project has no class cache yet,
   - picks a free port and starts Godot.
2. The bridge listens on `127.0.0.1:<port>`. It waits until `mm_renderer` has a rendering
   device before it answers requests, so the first `ping` returns only once rendering works.
3. Requests are handled one at a time. Graphs are kept in memory, keyed by `graph_id`.
4. Shutdown:
   - When the server exits, it sends `quit`, waits up to 5 s, then kills the process tree.
     On Windows, `*_console.exe` is a launcher that starts the real Godot as a child process.
   - If the server dies without warning, the operating system closes the socket. The bridge
     sees the disconnect and quits, so no Godot process is left behind.

## Wire protocol

One JSON object per line, in each direction:

```json
→ {"id": 7, "method": "connect", "params": {"graph_id": "g1", "from": "bricks_1", "to": "Material", "to_port": "albedo"}}
← {"id": 7, "result": {"connected": "bricks_1:0 -> Material:0", "from_type": "f", "to_type": "rgb"}}
← {"id": 8, "error": "no node named 'nope'. Nodes: Material, bricks_1"}
```

Each method `x` is a `cmd_x(params)` function in `bridge.gd`. The methods are: `ping`,
`list_graphs`, `new_material`, `load_material`, `close_graph`, `save_material`, `get_graph`,
`get_node`, `describe_node_type`, `add_node`, `remove_node`, `connect`, `disconnect`,
`set_parameters`, `undo`, `get_graph_data`, `set_graph_data`, `auto_layout`, `render_node`,
`list_export_profiles`, `export_material`, `preview_material`, `quit`.

The socket is bound to loopback only and has no authentication. Any local process could
connect while the engine is running. Keep this in mind on shared machines.

## Rendering paths

| Tool | How it renders |
| --- | --- |
| `render_node` | `MMGenBase.render_output()`: the node's generated GLSL runs as a compute shader, read back as an `Image` |
| `export_material` | `MMGenMaterial.export_material(prefix, profile, size, command_line=true)`: Material Maker's own export templates |
| `preview_material` | Exports at `texture_size` to a temp folder, builds a `StandardMaterial3D` (ORM packed as AO=R, roughness=G, metallic=B), and renders it in a `SubViewport` with a procedural sky and a directional light |

## Undo

Before each change, the graph is serialized and pushed onto a per-graph stack (up to 40
entries). `undo` rebuilds the graph from the last snapshot. This is simple and reliable for
graphs of normal size.

## Node catalog

`search_nodes` reads `material_maker/library/base.json` and `addons/material_maker/nodes/*.mmg`
directly from Python, so searching works without starting Godot. `describe_node_type` and
`add_node` go through the engine, so ports and parameters are always exactly what Material
Maker computes.
