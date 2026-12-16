# matforge-mcp

**Procedural PBR materials for AI agents.** An [MCP](https://modelcontextprotocol.io) server that
drives [Material Maker](https://github.com/RodZill4/material-maker)'s real engine without its UI.
An agent such as Claude Code can build node graphs, render and inspect every step, preview the lit
material, and export texture sets straight into a Godot, Unity, Unreal or Blender project.

<p align="center">
  <img src="docs/images/bricks_sphere.png" width="256" alt="Brick material built by an agent, previewed on a sphere">
  <img src="docs/images/rusted_metal_cube.png" width="256" alt="Material Maker's rusted metal example rendered on a cube">
  <br>
  <img src="docs/images/bricks_channels.png" width="512" alt="Albedo and normal channels of the brick material">
</p>

- **Real engine.** Uses Material Maker's own loader, 400+ node library, shader generator, GPU
  renderer and export profiles, so exported textures are the same ones the app would produce.
- **No GUI needed.** Godot runs Material Maker's engine in an invisible 1×1 off-screen window.
  It starts on the first tool call and stops when the MCP server stops, even after a crash.
- **Agents can see their work.** `render_node` returns any node's output as an image, and
  `preview_material` returns a lit sphere, cube, plane or cylinder plus a channel strip.
- **Stays editable.** Graphs save as normal `.ptex` files that open in the Material Maker app.
- **Game-ready export.** Godot 4 (Standard/ORM), Unity (3D/URP/HDRP), Unreal 4/5, Blender and GLTF.

> matforge-mcp is an independent project. It is not affiliated with or endorsed by Material Maker
> or its authors.

## How it works

```
MCP client ──stdio──▶ matforge-mcp (Python) ──loopback TCP, JSON lines──▶ Godot 4
(Claude Code, ...)    tools, node catalog,                                running Material Maker's
                      process management                                  engine via res://mcp_bridge/
```

The repo has two parts:

| Part | What it does |
| --- | --- |
| [`matforge_mcp/server.py`](matforge_mcp/server.py) | The MCP tools. Searches the node library offline, starts and stops the engine. |
| [`matforge_mcp/bridge/bridge.gd`](matforge_mcp/bridge/bridge.gd) | A Godot scene copied into your Material Maker checkout. It holds graphs in memory and serves requests. |

See [docs/architecture.md](docs/architecture.md) for the protocol and design.

## Requirements

| | Version |
| --- | --- |
| OS | Windows 10/11 (tested). Linux and macOS should work but are untested. |
| GPU | Any Vulkan-capable GPU (rendering uses Godot's RenderingDevice) |
| Godot | **4.7.x**, matching `config/features` in Material Maker's `project.godot`. On Windows, use the `*_console.exe` build. |
| Python tooling | [uv](https://docs.astral.sh/uv/) (Python 3.10+ is installed by uv if needed) |
| git | To fetch Material Maker |

> [!IMPORTANT]
> **Windows: keep paths short.** Godot and some Python wheels fail on paths longer than 260
> characters. Install everything near the drive root, for example `C:\mm\`.

## Install

```powershell
git clone https://github.com/Poogni/matforge-mcp C:\mm\matforge-mcp
cd C:\mm\matforge-mcp
$env:MM_GODOT = "C:\path\to\Godot_v4.7.2-stable_win64_console.exe"
uv run matforge-mcp setup C:\mm\material-maker
```

`setup` clones Material Maker into `C:\mm\material-maker`, copies the bridge into it as
`mcp_bridge/`, and runs Godot's one-time project import (about 1 minute). The first `uv run`
also creates the Python environment in `.venv`.

### Register with Claude Code

```powershell
claude mcp add matforge --scope user -e MM_PROJECT=C:\mm\material-maker -e MM_GODOT=C:\path\to\Godot_v4.7.2-stable_win64_console.exe -- uv run --no-sync --directory C:\mm\matforge-mcp python -m matforge_mcp
```

`--no-sync` and `python -m` matter: without them `uv` re-checks and may reinstall the package
on every launch, and two clients starting at once can collide on the locked
`matforge-mcp.exe`. After `git pull`, run `uv sync` once in the repo folder.

Or add it to a project's `.mcp.json` (see [examples/mcp.json](examples/mcp.json)):

```json
{
  "mcpServers": {
    "matforge": {
      "command": "uv",
      "args": ["run", "--no-sync", "--directory", "C:\\mm\\matforge-mcp", "python", "-m", "matforge_mcp"],
      "env": {
        "MM_PROJECT": "C:\\mm\\material-maker",
        "MM_GODOT": "C:\\path\\to\\Godot_v4.7.2-stable_win64_console.exe"
      }
    }
  }
}
```

Any other MCP client that can launch a stdio server works the same way.

### Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `MM_PROJECT` | (required) | Path to the Material Maker source checkout |
| `MM_GODOT` | searched on `PATH`, Desktop, Downloads | Godot 4 executable (`*_console.exe` on Windows) |
| `MM_LOG_DIR` | `~/.matforge-mcp` | Where `bridge.log` is written |
| `MM_START_TIMEOUT` | `120` | Seconds to wait for the engine to come up |
| `MM_CALL_TIMEOUT` | `600` | Seconds a tool waits for the engine before returning (the job keeps running and graphs are kept) |

## Usage

Ask your agent in plain language:

> Make a mossy cobblestone material, show it on a sphere, then export it for Godot 4 into
> `C:/game/materials/cobble/` and save the editable `.ptex` next to it.

A typical tool sequence:

```text
new_material                        → graph_id "g1"
search_nodes("cobble")              → candidate pattern nodes
add_node(g1, type="...")            → returns the node name, ports and parameters
connect_nodes(g1, "colorize_1", "Material", to_port="albedo")
render_node(g1, "colorize_1")       → image of that node's output
preview_material(g1, mesh="sphere") → lit preview + channel strip
set_parameters(g1, "bricks_1", {"rows": 10, "bevel": 0.2})
export_material(g1, "C:/game/materials/cobble", name="cobble", profile="Godot/Godot 4 Standard")
save_material(g1, "C:/game/materials/cobble/cobble.ptex")
```

You can also start from one of Material Maker's bundled examples (`list_examples`, then
`load_material`).

## Tools

| Area | Tools |
| --- | --- |
| Discovery | `mm_status`, `search_nodes`, `describe_node_type`, `list_examples` |
| Graphs | `new_material`, `load_material`, `save_material`, `list_graphs`, `close_graph`, `get_graph`, `get_node` |
| Editing | `add_node`, `remove_node`, `connect_nodes`, `disconnect_input`, `set_parameters`, `undo`, `auto_layout` |
| Raw JSON | `get_graph_json`, `set_graph_json` |
| Visual | `render_node`, `preview_material` |
| Export | `list_export_profiles`, `export_material` |
| Debug | `bridge_log` |

Full parameters and examples: [docs/tools.md](docs/tools.md).

Inputs are forgiving:

- Ports can be an index or a name. `"albedo"` matches `albedo_tex`.
- Colors can be `"#rrggbb"`.
- Enum parameters accept the option name.
- Float parameters also accept expressions.
- Gradients can be written as `{"points": [{"pos": 0, "color": "#000000"}, ...]}`.

## Performance

Measured on an RTX 3060 at 512×512:

| Operation | Time |
| --- | --- |
| Engine start (first call only) | ~8 s |
| `render_node` | ~0.2 s |
| `preview_material` | ~3 s |
| `export_material` | < 1 s |

## Limitations

- Graphs live in the engine's memory. Call `save_material` to keep them in your project. Every
  change is also autosaved to `~/.matforge-mcp/autosave/`, and open graphs are restored if the
  engine restarts.
- Painting projects (`.mmpp`) and nodes that bake from a loaded mesh are not exposed yet.
- Material Maker logs some harmless errors to `bridge.log`: Steam not running, and texture
  cleanup at exit.

More help: [docs/troubleshooting.md](docs/troubleshooting.md).

## Related

- [Material Maker](https://github.com/RodZill4/material-maker) by Rodolphe Suescun and
  contributors: the engine this project drives.
- [materialpilot](https://github.com/SS-360/materialpilot) takes a different approach: an MCP
  bridge into the running Material Maker GUI.

## License

[MIT](LICENSE). Material Maker itself is MIT-licensed and is downloaded separately by `setup`.
None of its code is included in this repository. The example images were rendered with
Material Maker.
