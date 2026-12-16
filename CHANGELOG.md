# Changelog

## 0.2.0 - 2026-12-16

Fixes for problems found while using the server on a Unity project.

### Unity export
- Smoothness is now `1 - roughness`. A graph without a roughness map used to export its
  roughness value as Unity smoothness, so rough materials came out glossy.
- Metal/smoothness, mask map, occlusion and height maps are imported as linear data instead
  of sRGB colour.
- The URP `.mat` no longer has the stray bracket in `_Smoothness`. Shader keywords (parallax,
  normal, metallic map, occlusion, emission, HDRP mask/height) are only enabled for maps that
  were exported. `_Metallic` and base colour follow the Material node.
- Texture `.meta` files are written as clean space-indented YAML, with the normal map settings
  at the right level. GUIDs are preserved, and `.mat` texture slots point at them.
- Re-exporting repairs files from earlier exports. A `.mat` edited in Unity is kept unless
  `replace_engine_files=True`.

### Reliability
- Launch with `uv run --no-sync ... python -m matforge_mcp`. The old `uv run matforge-mcp` could
  reinstall the package on every start, and overlapping starts failed on the locked `.exe`.
- A slow tool call no longer restarts the engine and wipes every open graph. The call returns an
  error, the engine keeps working, and graphs are kept. `MM_CALL_TIMEOUT` sets the wait (default
  600 s).
- Every change to a graph is autosaved. After a crash or `restart_engine`, open graphs come back
  with the same `graph_id`.
- New `restart_engine` tool.

### Nodes
- Stepped (constant) gradients take each stop as the left edge of its band, matching what you
  see. Before, Material Maker moved the stops to band centres. Gradient values are now reported
  as `{"interpolation": "constant", "points": [{"pos", "color"}]}` and round-trip unchanged.
  Interpolation accepts names.
- `render_node` returns pixel stats and warns when an output is a flat colour, listing the
  unconnected inputs.
- `describe_node_type`, `add_node` and flat renders include notes for nodes with pitfalls:
  `tiler` (needs its `in` input) and `bricks3` (mortar/bevel/round scale with the row height).
- Node descriptions report the node's real type (e.g. `bricks3`) instead of `shader`.

## 0.1.0 - 2026-12-16

First release.

- Godot bridge scene that runs Material Maker's engine without its UI, served over loopback TCP.
- MCP server with 25 tools:
  - offline node search and node description
  - graph create, load and save
  - node add, remove, connect, disconnect and parameter editing, with undo
  - raw `.ptex` JSON access
  - node output rendering and lit 3D material previews
  - export through every Material Maker export profile
- `matforge-mcp setup <dir>` clones Material Maker, installs the bridge and imports the project.
- The engine shuts itself down when the MCP server exits or crashes.
