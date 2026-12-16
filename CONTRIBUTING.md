# Contributing

Issues and pull requests are welcome.

## Development setup

```powershell
git clone <your fork> C:\mm\matforge-mcp
cd C:\mm\matforge-mcp
uv sync
$env:MM_GODOT = "C:\path\to\Godot_v4.7.x-stable_win64_console.exe"
uv run matforge-mcp setup C:\mm\material-maker
```

## Layout

- `matforge_mcp/server.py`: MCP tool definitions. Keep tool docstrings clear, because they are
  what the agent reads.
- `matforge_mcp/bridge_client.py`: Godot process management and the socket client.
- `matforge_mcp/catalog.py`: offline node-library index.
- `matforge_mcp/bridge/bridge.gd`: the Godot side. Each `cmd_<name>(params)` function is one
  protocol method.

## Adding a capability

1. Add `cmd_<name>` to `bridge.gd`. Return a Dictionary or Array, or `_err("message")` on
   failure. Call `_push_history(graph_id)` before changing a graph.
2. Add a tool in `server.py` that calls `_call("<name>", ...)`.
3. Document it in `docs/tools.md` and `CHANGELOG.md`.

The server copies bridge files into the Material Maker checkout automatically, so a restart of
the MCP server picks up changes to `bridge.gd`.

## Rules

- Never print to stdout from the Python server. stdout carries the MCP protocol; use `log()`,
  which writes to stderr.
- Do not commit Material Maker code. It is downloaded by `setup`.
- Before opening a PR, test against a real engine: create a material, render a node, preview
  it, and export it.
