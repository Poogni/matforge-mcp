# Changelog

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
