# Tool reference

Every tool that works on a graph takes a `graph_id`, returned by `new_material`,
`load_material` or `set_graph_json`. Node names are returned by `add_node` and `get_graph`.
Material Maker renames a node if its name is already taken, so always use the returned name.

Errors come back as tool errors with a message the agent can act on. For example, an unknown
port lists the available ports, and an unknown node lists the nodes in the graph.

## Discovery

### `mm_status()`
Starts the engine if needed. Reports the Godot and Material Maker versions, the GPU, and the
open graphs. This is a good first call to check that the setup works.

### `search_nodes(query="", limit=25)`
Searches the node library offline, without starting the engine. It matches words in node names,
library paths and descriptions. An empty query lists the library categories (Simple, Pattern,
Noise, Filter, Transform, 3D, Workflow, Miscellaneous).

Each result has a `type` (a node definition, e.g. `voronoi2`), a `library_item` (a library
path, e.g. `Noise/Voronoi`, which may carry preset parameters or be a composite node), or both.
Either can be passed to `add_node` and `describe_node_type`.

### `describe_node_type(type=None, library_item=None)`
Shows a node's inputs, outputs and parameters, including types, ranges, defaults, enum options
and descriptions.

### `list_examples()`
Lists the absolute paths of the example `.ptex` files bundled with Material Maker (bricks, wood,
marble, rusted metal, lava, ...).

## Graphs

### `new_material(size_power=11)`
Creates a graph that contains only the `Material` output node. `size_power` sets the default
texture size as a power of two (11 = 2048 px).

The `Material` node's inputs are: `albedo`, `metallic`, `roughness`, `emission`, `normal`,
`ao`, `depth`, `opacity`, `sss`.

### `load_material(path)` / `save_material(graph_id, path=None, auto_layout=True)`
Opens or saves a `.ptex` file. When `path` is omitted, `save_material` reuses the last path.
`auto_layout` tidies node positions first so the graph is readable in the Material Maker app.

### `list_graphs()` / `close_graph(graph_id)`
List the open graphs, or drop one from memory. Closing does not save.

### `get_graph(graph_id, details=False)`
Shows every node with its parameter values, inputs (including what feeds each one) and outputs,
plus the connection list. `details=True` adds ranges, options and descriptions.

### `get_node(graph_id, node)`
Shows a single node in full detail.

## Editing

All editing tools record undo history (up to 40 steps per graph).

### `add_node(graph_id, type=None, library_item=None, name=None, parameters=None, position=None, seed=None)`
```json
{"graph_id": "g1", "type": "bricks", "parameters": {"rows": 8, "columns": 4, "bevel": 0.15}}
```
Returns the node's actual name, ports and parameters. `position` is `[x, y]`; when omitted, the
node is placed automatically. `seed` (0..1) locks the node's random seed.

### `remove_node(graph_id, node)`
Deletes the node and its connections.

### `connect_nodes(graph_id, from_node, to_node, from_port=0, to_port=0)`
```json
{"graph_id": "g1", "from_node": "colorize_1", "to_node": "Material", "to_port": "albedo"}
```
A port can be an index, a name (`albedo` also matches `albedo_tex`) or a label. Connecting
into an input replaces whatever was linked there. Connections that would create a loop are
refused. When the port types differ (e.g. `rgba` → `rgb`), the result includes a note.
Material Maker converts between types automatically.

### `disconnect_input(graph_id, node, port)`
Removes the link into one input.

### `set_parameters(graph_id, node, parameters, seed=None)`
```json
{"graph_id": "g1", "node": "colorize_1",
 "parameters": {"gradient": {"interpolation": "linear", "points": [
   {"pos": 0.0, "color": "#1d3b1a"}, {"pos": 1.0, "color": "#7fa35a"}]}}}
```
Value formats:

| Parameter type | Accepted values |
| --- | --- |
| float | number, or an expression string such as `"$scale*2"` |
| color | `"#rrggbb"`, `"#rrggbbaa"`, `[r, g, b, a]`, `{"r":..,"g":..,"b":..,"a":..}` |
| enum | index, or the option's name or value (e.g. `"Herringbone"`) |
| boolean | `true` / `false` |
| gradient | `{"points": [{"pos", "color"} or {"pos", "r", "g", "b", "a"}], "interpolation": "constant" \| "linear" \| "smooth" \| "cubic"}` (or 0-3) |
| other | Material Maker's serialized form (`{"type": "Curve", ...}`, `{"type": "Polygon", ...}`, ...) |

Stepped gradients: with `"interpolation": "constant"` each point's `pos` is the **left edge** of
its colour band, so `[{0, A}, {0.3, B}, {0.7, C}]` gives A on 0-0.3, B on 0.3-0.7 and C on
0.7-1. The tools convert this to Material Maker's internal paired-stop format. Gradient values
reported by `get_node` and `set_parameters` use the same friendly form, so they can be passed
back unchanged.

### `undo(graph_id)`
Reverts the last change made through these tools.

### `auto_layout(graph_id)`
Arranges nodes in columns from left to right, following the data flow.

## Raw JSON

### `get_graph_json(graph_id)` / `set_graph_json(data, graph_id=None)`
Read or replace the whole graph as Material Maker's `.ptex` JSON. This is useful for bulk
edits, or for pasting a graph copied from the Material Maker app or its website. Without a
`graph_id`, `set_graph_json` creates a new graph.

## Visual

### `render_node(graph_id, node, output=0, size=512, path=None)`
Renders one node output to a PNG and returns it as an image. Greyscale and other output types
are converted to a viewable image, the same way the app's preview does. `path` saves the PNG
to a chosen location; by default it goes to a temp folder.

The result includes `stats` (min, max and mean colour). When the output is a single flat colour
it adds a `warning` that lists the node's unconnected inputs, and the node's `notes` if it has
any. A flat output usually means a required input is missing (for example `tiler` needs its
`in` input) or a parameter is outside a useful range.

`describe_node_type` and `add_node` also return `notes` for nodes with known pitfalls:

- `tiler`: connect the tile shape to `in`; unconnected, the output is black.
- `bricks3`: `mortar`, `bevel` and `round` are fractions of the row height (1/rows), so with
  `rows=1` the defaults eat narrow bricks entirely. Use small values or the `bricks` node.

### `preview_material(graph_id, mesh="sphere", size=512, texture_size=512, uv_scale=1.0, path=None)`
Exports the material's maps, builds a `StandardMaterial3D` from them and renders it with a sky
light and a directional light. `mesh` is `sphere`, `cube`, `plane` or `cylinder`. It returns
two images: the lit render and a strip of the channel maps (in the order given by
`channel_order`).

## Export

### `list_export_profiles(graph_id)`
Lists the targets the graph's Material node supports. For the standard material these are:
`Blender`, `GLTF/Plane`, `Godot/Godot 3 Spatial`, `Godot/Godot 4 ORM`,
`Godot/Godot 4 Standard`, `Unity/3D`, `Unity/HDRP`, `Unity/URP`, `Unreal/Unreal Engine 4`,
`Unreal/Unreal Engine 5`.

### `export_material(graph_id, output_dir, name="material", profile="Godot/Godot 4 Standard", size=0, replace_engine_files=False)`
Writes the texture maps, plus an engine material file where the profile has one (for example a
`.tres` for Godot), into `output_dir`. Files are named `<name>_albedo.png`, `<name>_normal.png`,
and so on. In most profiles, a map is exported only if its Material input is connected. `size`
is in pixels; `0` uses the material's own size.

Re-exporting overwrites the texture PNGs. Engine material files that already exist are kept:
Godot `.tres`, Unity `.mat` and `.png.meta`, and GLTF `.gltf`. This is Material Maker's
command-line behavior, and it preserves edits and Unity GUIDs in your game project. Pass
`replace_engine_files=True` to regenerate them; Unity `.meta` GUIDs are kept either way, so
references in your scenes stay intact. The result's `new_files` lists what was actually created.

#### Unity profiles

Material Maker's own Unity templates have bugs, so after exporting to `Unity/3D`, `Unity/URP`
or `Unity/HDRP` the server repairs the files and reports what it did in `unity_fixes`:

- **Colour space.** Only albedo and emission are sRGB. Metal/smoothness, mask map, occlusion,
  height and normal maps are imported as linear data.
- **Texture .meta files** are written as clean, space-indented YAML with the normal map marked
  as a normal map. A `.meta` that Unity has already re-saved only gets its colour space and
  texture type corrected.
- **Smoothness.** Unity uses smoothness = 1 - roughness. Without a roughness or metallic map,
  `_Smoothness` (URP), `_Glossiness` (Built-in) or `_Smoothness` (HDRP) is set to
  `1 - roughness`. With a map, the scale is 1 and the map's alpha carries smoothness.
- **.mat file.** The URP `_Smoothness: 0.95)` stray bracket and the mis-indented
  `_MetallicGlossMap` are fixed. Shader keywords (`_NORMALMAP`, `_PARALLAXMAP`,
  `_METALLICSPECGLOSSMAP`, `_OCCLUSIONMAP`, `_EMISSION`, HDRP `_MASKMAP`, `_HEIGHTMAP`, ...)
  are enabled only for maps that exist. `_Metallic` and the base colour follow the Material
  node's parameters. Texture slots point at the GUIDs in the `.meta` files.

A `.mat` you have edited in Unity (one without Material Maker's broken signature) is left
alone unless you pass `replace_engine_files=True`. Re-exporting into a folder exported by an
older version repairs those files.

## Debug

### `restart_engine()`
Kills the engine and starts a fresh one. Every open graph is restored from autosave under the
same `graph_id`. Use it when a long job seems stuck.

### `bridge_log(lines=40)`
Shows the end of the engine log with the known-harmless noise filtered out. Check it for shader
compile errors when a render fails.
