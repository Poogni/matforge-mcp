# Troubleshooting

Start with the `mm_status` tool, then `bridge_log`. The full log is at
`~/.matforge-mcp/bridge.log` (or `$MM_LOG_DIR/bridge.log`). It is overwritten each time the
engine starts.

## `Could not find type "ColorSwap"` / `Failed to compile depended scripts` (Windows)

The Material Maker checkout is at a path that is too long. Godot cannot read files past
Windows' 260-character limit, and Material Maker has deeply nested files. Move the checkout
somewhere short, such as `C:\mm\material-maker`, then re-run
`uv run matforge-mcp setup C:\mm\material-maker`.

## `ImportError: cannot import name '__version__' from 'pydantic_core'`

This is the same path-length problem, this time in the Python virtual environment. Keep
`matforge-mcp` itself at a short path too, or point uv somewhere short with
`UV_PROJECT_ENVIRONMENT=C:\mm\venv`.

## `Godot 4 not found`

Set `MM_GODOT` to the Godot executable. On Windows, use the `*_console.exe` build. It is the one
this project is tested with, and it reliably writes engine output to `bridge.log`.

## Godot version mismatch / many script errors

Material Maker's `master` branch targets a specific Godot version (see `config/features` in its
`project.godot`; at the time of writing, `4.7`). Use that version, or check out the Material
Maker tag that matches your Godot, then run the import again:

```powershell
godot_console.exe --headless --path C:\mm\material-maker --import
```

## `could not connect to the bridge (timed out)`

- Check `bridge.log` for script errors (see the sections above).
- A first start right after a fresh import can be slow. Raise `MM_START_TIMEOUT`.
- Make sure the machine has a Vulkan-capable GPU and up-to-date drivers. Rendering needs a real
  rendering device.

## `... did not finish within N s`

The engine is still working (a large graph or a big export can take minutes). Nothing is lost:
the engine keeps running, open graphs are kept, and the next call waits for the job to finish.
Raise `MM_CALL_TIMEOUT` if it happens often, or call `restart_engine` if the job seems stuck.

## `the engine stopped while running ...`

The Godot process exited during a request, which usually means a crash. Look at the end of
`bridge.log` (the previous run is kept as `bridge.log.1`). The next tool call starts a fresh
engine and restores the open graphs from autosave.

## Recovering graphs

Every change to an open graph is mirrored to
`~/.matforge-mcp/autosave/<session>/<graph_id>.ptex` (the folder is shown by `mm_status`). After
a restart the graphs come back automatically. If the MCP server itself was closed, open one of
those `.ptex` files with `load_material`, or in the Material Maker app. The ten most recent
sessions are kept.

## `The process cannot access the file ... matforge-mcp.exe` on connect

The MCP client launched the server with `uv run matforge-mcp`, which may reinstall the package
on each launch. Two launches at once then collide on the locked `.exe`. Register the server with
`uv run --no-sync --directory <repo> python -m matforge_mcp` instead (see the README), and run
`uv sync` yourself after updating.

## A render is black or fails

Check the `warning` in the `render_node` result: it lists unconnected inputs and node notes. Then
call `bridge_log`. Shader compile errors from the node's generated GLSL appear there. A
float-parameter expression that does not parse is a common cause.

## Known harmless log lines

- `Did Steam initialize?` / `Steam may not be initialized`: Material Maker's optional Steam
  integration.
- `Cannot open user://export_targets`: no custom export targets are defined.
- `Cannot update material_..._texture_...`: Material Maker's internal preview buffers, which
  are not used here.
- `data.tree is null` / `process_frame on a null instance` at exit: Material Maker freeing
  textures during shutdown.

## Leftover Godot processes

These should not happen. The bridge quits when its connection drops. If you find one, stop it
from Task Manager, and please open an issue with your `bridge.log`.
