extends Node
## Headless(-ish) Material Maker bridge.
##
## Runs inside the Material Maker Godot project (copied to res://mcp_bridge/) without the
## editor UI. It keeps material graphs in memory and answers newline-delimited JSON requests
## on a loopback TCP socket:  {"id": 1, "method": "add_node", "params": {...}}
## Responses:                {"id": 1, "result": ...}  or  {"id": 1, "error": "message"}
##
## Launch:  godot --path <material-maker> res://mcp_bridge/bridge.tscn -- --port 47110

const HISTORY_LIMIT := 40
const DEFAULT_PORT := 47110
const PREVIEW_PROFILE := "Godot/Godot 4 Standard"

var server : TCPServer = TCPServer.new()
var client : StreamPeerTCP = null
var had_client : bool = false
var buffer : PackedByteArray = PackedByteArray()
var queue : Array = []
var busy : bool = false
var ready_to_serve : bool = false

var graphs : Dictionary = {}      # graph_id -> MMGenGraph
var history : Dictionary = {}     # graph_id -> Array of serialized graphs (undo)
var graph_paths : Dictionary = {} # graph_id -> last saved/loaded .ptex path
var next_graph_id : int = 1
var library_cache : Array = []

var preview_viewport : SubViewport = null


func _ready() -> void:
	var port := DEFAULT_PORT
	var args := OS.get_cmdline_user_args()
	for i in args.size():
		if args[i] == "--port" and i + 1 < args.size():
			port = int(args[i + 1])
	# Keep the (1x1, borderless) window out of the way; rendering still needs a real device.
	DisplayServer.window_set_position(Vector2i(-10000, -10000))
	var err := server.listen(port, "127.0.0.1")
	if err != OK:
		printerr("MCP_BRIDGE_ERROR cannot listen on port %d (%s)" % [port, error_string(err)])
		get_tree().quit(1)
		return
	# Wait for Material Maker's renderer to have a rendering device.
	for i in 600:
		if mm_renderer.rendering_device != null:
			break
		await get_tree().process_frame
	for i in 5:
		await get_tree().process_frame
	ready_to_serve = true
	print("MCP_BRIDGE_READY %d" % port)


func _process(_delta : float) -> void:
	if client == null:
		if server.is_connection_available():
			client = server.take_connection()
			had_client = true
		return
	client.poll()
	var status := client.get_status()
	if status != StreamPeerTCP.STATUS_CONNECTED:
		if status == StreamPeerTCP.STATUS_NONE or status == StreamPeerTCP.STATUS_ERROR:
			# The MCP server went away: exit so no orphan Godot process stays around.
			get_tree().quit()
		return
	var available := client.get_available_bytes()
	if available > 0:
		var data : Array = client.get_data(available)
		if data[0] == OK:
			buffer.append_array(data[1])
			_split_requests()
	if ready_to_serve and not busy and not queue.is_empty():
		_run(queue.pop_front())


func _split_requests() -> void:
	while true:
		var nl := buffer.find(10)
		if nl == -1:
			return
		var line := buffer.slice(0, nl).get_string_from_utf8()
		buffer = buffer.slice(nl + 1)
		if line.strip_edges() != "":
			queue.push_back(line)


func _send(obj : Dictionary) -> void:
	if client == null:
		return
	var text := JSON.stringify(obj) + "\n"
	client.put_data(text.to_utf8_buffer())


func _run(line : String) -> void:
	busy = true
	var req = JSON.parse_string(line)
	if not req is Dictionary or not req.has("method"):
		_send({ id=null, error="invalid request" })
		busy = false
		return
	var id = req.get("id")
	var params : Dictionary = req.get("params", {}) if req.get("params") is Dictionary else {}
	var method : String = "cmd_" + str(req.method)
	if not has_method(method):
		_send({ id=id, error="unknown method " + str(req.method) })
		busy = false
		return
	var result = await call(method, params)
	if result is Dictionary and result.has("__error"):
		_send({ id=id, error=result.__error })
	else:
		_send({ id=id, result=_to_json(result) })
	busy = false


# ---------------------------------------------------------------- helpers

func _err(message : String) -> Dictionary:
	return { __error=message }

func _is_err(v) -> bool:
	return v is Dictionary and v.has("__error")

func _to_json(v):
	match typeof(v):
		TYPE_COLOR:
			return "#" + v.to_html(true)
		TYPE_VECTOR2, TYPE_VECTOR2I:
			return { x=v.x, y=v.y }
		TYPE_DICTIONARY:
			var d := {}
			for k in v.keys():
				d[str(k)] = _to_json(v[k])
			return d
		TYPE_ARRAY, TYPE_PACKED_STRING_ARRAY, TYPE_PACKED_FLOAT32_ARRAY, TYPE_PACKED_INT32_ARRAY:
			var a := []
			for e in v:
				a.push_back(_to_json(e))
			return a
		TYPE_OBJECT:
			if v != null and v.has_method("serialize"):
				return _to_json(v.serialize())
			return str(v)
		TYPE_STRING_NAME, TYPE_NODE_PATH:
			return str(v)
	return v

func _get_graph(params : Dictionary):
	var gid := str(params.get("graph_id", ""))
	if not graphs.has(gid):
		return _err("unknown graph_id '%s' (open one with new_material or load_material)" % gid)
	return graphs[gid]

func _get_gen(graph : MMGenGraph, node_name) :
	var n := str(node_name)
	if not graph.has_node(NodePath(n)):
		var names := []
		for c in graph.get_children():
			if c is MMGenBase:
				names.push_back(str(c.name))
		return _err("no node named '%s'. Nodes: %s" % [n, ", ".join(names)])
	return graph.get_node(NodePath(n))

func _push_history(gid : String) -> void:
	if not history.has(gid):
		history[gid] = []
	history[gid].push_back(graphs[gid].serialize())
	if history[gid].size() > HISTORY_LIMIT:
		history[gid].pop_front()

func _register_graph(gen : MMGenBase) -> String:
	var gid := "g%d" % next_graph_id
	next_graph_id += 1
	add_child(gen)
	graphs[gid] = gen
	history[gid] = []
	return gid

func _port_label(def : Dictionary, index : int) -> String:
	for k in [ "name", "shortdesc", "label" ]:
		if def.has(k) and str(def[k]).strip_edges() != "":
			return str(def[k]).strip_edges()
	return str(index)

func _resolve_port(defs : Array, port, kind : String):
	if port is float or port is int:
		var i := int(port)
		if i < 0 or i >= defs.size():
			return _err("%s port %d out of range (0..%d)" % [kind, i, defs.size() - 1])
		return i
	var p := str(port).strip_edges().to_lower()
	if p.is_valid_int():
		return _resolve_port(defs, int(p), kind)
	for i in defs.size():
		for k in [ "name", "shortdesc", "label" ]:
			if defs[i].has(k):
				var candidate := str(defs[i][k]).strip_edges().to_lower()
				if candidate == p or candidate.trim_suffix("_tex") == p or candidate.trim_suffix(":") == p:
					return i
	var labels := []
	for i in defs.size():
		labels.push_back("%d:%s" % [i, _port_label(defs[i], i)])
	return _err("unknown %s port '%s'. Available: %s" % [kind, str(port), ", ".join(labels)])

func _coerce_value(def : Dictionary, value):
	if value is Dictionary and value.has("type"):
		return MMType.deserialize_value(value)
	var t := str(def.get("type", ""))
	match t:
		"color":
			if value is String:
				return Color.html(value)
			if value is Array:
				return Color(value[0], value[1], value[2], value[3] if value.size() > 3 else 1.0)
			if value is Dictionary:
				return Color(value.get("r", 0.0), value.get("g", 0.0), value.get("b", 0.0), value.get("a", 1.0))
		"enum":
			if value is String and not value.is_valid_int():
				var values : Array = def.get("values", [])
				for i in values.size():
					if str(values[i].get("name", "")).to_lower() == value.to_lower() or str(values[i].get("value", "")).to_lower() == value.to_lower():
						return i
				return _err("unknown enum value '%s'" % value)
			return int(value)
		"boolean":
			return bool(value)
		"size":
			return int(value)
		"float":
			if value is String:
				return value  # expression, e.g. "$param*2"
			return float(value)
		"gradient":
			if value is Dictionary and value.has("points"):
				var points := []
				for p in value.points:
					var c : Color = Color.html(p.color) if p.has("color") else Color(p.get("r", 0.0), p.get("g", 0.0), p.get("b", 0.0), p.get("a", 1.0))
					points.push_back({ pos=float(p.get("pos", 0.0)), r=c.r, g=c.g, b=c.b, a=c.a })
				return MMType.deserialize_value({ type="Gradient", interpolation=int(value.get("interpolation", 1)), points=points })
	return value

func _set_params(gen : MMGenBase, values : Dictionary):
	var defs := {}
	for d in gen.get_parameter_defs():
		defs[d.name] = d
	for k in values.keys():
		if not defs.has(k):
			return _err("node '%s' has no parameter '%s'. Parameters: %s" % [gen.name, k, ", ".join(defs.keys())])
		var v = _coerce_value(defs[k], values[k])
		if _is_err(v):
			return _err("parameter '%s': %s" % [k, v.__error])
		gen.set_parameter(k, v)
	return true

func _describe_params(gen : MMGenBase, with_docs : bool) -> Array:
	var rv := []
	for d in gen.get_parameter_defs():
		var p := { name=d.name, type=d.get("type", ""), value=_to_json(MMType.serialize_value(gen.get_parameter(d.name))) }
		if with_docs:
			for k in [ "label", "shortdesc", "longdesc", "min", "max", "step", "default" ]:
				if d.has(k) and str(d[k]) != "":
					p[k] = _to_json(d[k])
			if d.has("values"):
				var names := []
				for v in d.values:
					names.push_back(v.get("name", v.get("value", "")))
				p["values"] = names
		rv.push_back(p)
	return rv

func _describe_ports(defs : Array, with_docs : bool) -> Array:
	var rv := []
	for i in defs.size():
		var p := { index=i, name=_port_label(defs[i], i), type=defs[i].get("type", "") }
		if with_docs and defs[i].has("longdesc"):
			p["description"] = defs[i].longdesc
		rv.push_back(p)
	return rv

func _describe_gen(gen : MMGenBase, graph : MMGenGraph, with_docs : bool) -> Dictionary:
	var d := { name=str(gen.name), type=gen.get_type(), label=gen.get_type_name(),
		position=[ int(gen.position.x), int(gen.position.y) ] }
	if with_docs and gen.get("shader_model") is Dictionary:
		var sm : Dictionary = gen.shader_model
		for k in [ "shortdesc", "longdesc" ]:
			if sm.has(k):
				d[k] = sm[k]
	d.parameters = _describe_params(gen, with_docs)
	var inputs := _describe_ports(gen.get_input_defs(), with_docs)
	if graph != null:
		for c in graph.connections:
			if c.to == gen.name and c.to_port < inputs.size():
				inputs[c.to_port]["from"] = "%s:%d" % [c.from, c.from_port]
	d.inputs = inputs
	d.outputs = _describe_ports(gen.get_output_defs(), with_docs)
	return d

func _tmp_dir() -> String:
	var dir := OS.get_user_data_dir().path_join("mcp_tmp").path_join(str(Time.get_ticks_usec()))
	DirAccess.make_dir_recursive_absolute(dir)
	return dir

func _material_node(graph : MMGenGraph):
	for c in graph.get_children():
		if c is MMGenBase and c.has_method("export_material"):
			return c
	return null


# ---------------------------------------------------------------- commands

func cmd_ping(_p : Dictionary):
	return { ok=true, godot=Engine.get_version_info().string,
		material_maker=ProjectSettings.get_setting("application/config/actual_release", "?"),
		renderer=RenderingServer.get_video_adapter_name(), graphs=graphs.keys() }

func cmd_list_graphs(_p : Dictionary):
	var rv := []
	for gid in graphs.keys():
		rv.push_back({ graph_id=gid, path=graph_paths.get(gid, ""), nodes=graphs[gid].get_child_count() })
	return rv

func cmd_new_material(p : Dictionary):
	var mat_type := str(p.get("material_type", "material"))
	var data := { type="graph", name="material", label="Material", node_position={x=0, y=0},
		nodes=[ { name="Material", type=mat_type, parameters={ size=int(p.get("size", 11)) }, node_position={x=0, y=0} } ],
		connections=[] }
	var gen = await mm_loader.create_gen(data)
	if gen == null:
		return _err("could not create material of type '%s'" % mat_type)
	var gid := _register_graph(gen)
	return { graph_id=gid, graph=cmd_get_graph({ graph_id=gid }) }

func cmd_load_material(p : Dictionary):
	var path := str(p.get("path", ""))
	if not FileAccess.file_exists(path):
		return _err("file not found: " + path)
	var gen = await mm_loader.load_gen(path)
	if gen == null:
		return _err("could not load " + path)
	var gid := _register_graph(gen)
	graph_paths[gid] = path
	return { graph_id=gid, graph=cmd_get_graph({ graph_id=gid }) }

func cmd_close_graph(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	var gid := str(p.graph_id)
	graphs.erase(gid)
	history.erase(gid)
	graph_paths.erase(gid)
	graph.queue_free()
	return { closed=gid }

func cmd_save_material(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	var path := str(p.get("path", graph_paths.get(str(p.graph_id), "")))
	if path == "":
		return _err("path is required (no previous path for this graph)")
	if path.get_extension() != "ptex":
		path += ".ptex"
	DirAccess.make_dir_recursive_absolute(path.get_base_dir())
	if bool(p.get("auto_layout", false)):
		cmd_auto_layout({ graph_id=p.graph_id })
	mm_loader.save_gen(path, graph)
	graph_paths[str(p.graph_id)] = path
	return { saved=path }

func cmd_get_graph(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	var with_docs := bool(p.get("details", false))
	var nodes := []
	for c in graph.get_children():
		if c is MMGenBase:
			nodes.push_back(_describe_gen(c, graph, with_docs))
	var conns := []
	for c in graph.connections:
		conns.push_back("%s:%d -> %s:%d" % [c.from, c.from_port, c.to, c.to_port])
	return { graph_id=str(p.graph_id), path=graph_paths.get(str(p.graph_id), ""), nodes=nodes, connections=conns }

func cmd_get_node(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	var gen = _get_gen(graph, p.get("node", ""))
	if _is_err(gen): return gen
	return _describe_gen(gen, graph, true)

func cmd_describe_node_type(p : Dictionary):
	var data : Dictionary
	if p.get("data") is Dictionary:
		data = p.data
	else:
		data = { type=str(p.get("type", "")) }
	var gen = await mm_loader.create_gen(data.duplicate(true))
	if gen == null:
		return _err("unknown node type '%s'" % str(p.get("type", "")))
	add_child(gen)
	var d := _describe_gen(gen, null, true)
	gen.queue_free()
	return d

func cmd_add_node(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	var data : Dictionary
	if p.get("data") is Dictionary:
		data = p.data.duplicate(true)
	else:
		if str(p.get("type", "")) == "":
			return _err("type is required")
		data = { type=str(p.type) }
	if p.has("name") and str(p.name) != "":
		data.name = str(p.name)
	elif not data.has("name"):
		data.name = str(data.get("type", "node")) + "_1"
	var pos = p.get("position")
	if pos is Array and pos.size() >= 2:
		data.node_position = { x=float(pos[0]), y=float(pos[1]) }
	elif not data.has("node_position"):
		var n : int = graph.get_child_count()
		data.node_position = { x=-300.0 - 40.0 * (n % 6), y=-200.0 + 60.0 * n }
	_push_history(str(p.graph_id))
	var gen = await mm_loader.create_gen(data)
	if gen == null:
		history[str(p.graph_id)].pop_back()
		return _err("unknown node type '%s' (use search_nodes)" % str(data.get("type", "")))
	if not graph.add_generator(gen):
		history[str(p.graph_id)].pop_back()
		return _err("could not add node (a graph can only hold one Material node)")
	if p.get("parameters") is Dictionary:
		var r = _set_params(gen, p.parameters)
		if _is_err(r):
			graph.remove_generator(gen)
			history[str(p.graph_id)].pop_back()
			return r
	if p.has("seed"):
		gen.seed_locked = true
		gen.seed_value = float(p.seed)
	return _describe_gen(gen, graph, bool(p.get("details", true)))

func cmd_remove_node(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	var gen = _get_gen(graph, p.get("node", ""))
	if _is_err(gen): return gen
	_push_history(str(p.graph_id))
	if not graph.remove_generator(gen):
		history[str(p.graph_id)].pop_back()
		return _err("node '%s' cannot be deleted" % str(p.node))
	return { removed=str(p.node) }

func cmd_connect(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	var from = _get_gen(graph, p.get("from", ""))
	if _is_err(from): return from
	var to = _get_gen(graph, p.get("to", ""))
	if _is_err(to): return to
	var fp = _resolve_port(from.get_output_defs(), p.get("from_port", 0), "output")
	if _is_err(fp): return fp
	var tp = _resolve_port(to.get_input_defs(), p.get("to_port", 0), "input")
	if _is_err(tp): return tp
	_push_history(str(p.graph_id))
	if not graph.connect_children(from, fp, to, tp):
		history[str(p.graph_id)].pop_back()
		return _err("connection refused (would create a loop?)")
	var ot := str(from.get_output_defs()[fp].get("type", ""))
	var it := str(to.get_input_defs()[tp].get("type", ""))
	var rv := { connected="%s:%d -> %s:%d" % [from.name, fp, to.name, tp], from_type=ot, to_type=it }
	if ot != it and ot != "" and it != "":
		rv["note"] = "types differ (%s -> %s); Material Maker converts automatically where possible" % [ot, it]
	return rv

func cmd_disconnect(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	var to = _get_gen(graph, p.get("to", ""))
	if _is_err(to): return to
	var tp = _resolve_port(to.get_input_defs(), p.get("to_port", 0), "input")
	if _is_err(tp): return tp
	_push_history(str(p.graph_id))
	var removed := []
	for c in graph.connections.duplicate():
		if c.to == to.name and c.to_port == tp:
			graph.disconnect_children_by_name(c.from, c.from_port, c.to, c.to_port)
			removed.push_back("%s:%d -> %s:%d" % [c.from, c.from_port, c.to, c.to_port])
	return { removed=removed }

func cmd_set_parameters(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	var gen = _get_gen(graph, p.get("node", ""))
	if _is_err(gen): return gen
	if not p.get("parameters") is Dictionary:
		return _err("parameters must be an object")
	_push_history(str(p.graph_id))
	var r = _set_params(gen, p.parameters)
	if _is_err(r):
		history[str(p.graph_id)].pop_back()
		return r
	if p.has("seed"):
		gen.seed_locked = true
		gen.seed_value = float(p.seed)
	return { node=str(gen.name), parameters=_describe_params(gen, false) }

func cmd_undo(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	var gid := str(p.graph_id)
	if history[gid].is_empty():
		return _err("nothing to undo")
	var data : Dictionary = history[gid].pop_back()
	var gen = await mm_loader.create_gen(data)
	if gen == null:
		return _err("undo failed")
	graph.queue_free()
	add_child(gen)
	graphs[gid] = gen
	return { undone=true, remaining=history[gid].size() }

func cmd_get_graph_data(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	return graph.serialize()

func cmd_set_graph_data(p : Dictionary):
	if not p.get("data") is Dictionary:
		return _err("data must be a Material Maker graph object (.ptex JSON)")
	var gen = await mm_loader.create_gen(p.data.duplicate(true))
	if gen == null:
		return _err("could not build a graph from data")
	if p.has("graph_id") and graphs.has(str(p.graph_id)):
		var gid := str(p.graph_id)
		_push_history(gid)
		graphs[gid].queue_free()
		add_child(gen)
		graphs[gid] = gen
		return { graph_id=gid }
	return { graph_id=_register_graph(gen) }

func cmd_auto_layout(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	# Longest-path layering, flowing left to right into the sinks.
	var gens := []
	for c in graph.get_children():
		if c is MMGenBase:
			gens.push_back(c)
	var depth := {}
	for g in gens:
		depth[str(g.name)] = 0
	for _i in gens.size():
		var changed := false
		for c in graph.connections:
			if depth.has(c.from) and depth.has(c.to) and depth[c.from] < depth[c.to] + 1:
				depth[c.from] = depth[c.to] + 1
				changed = true
		if not changed:
			break
	var columns := {}
	for g in gens:
		var d : int = depth[str(g.name)]
		if not columns.has(d):
			columns[d] = []
		columns[d].push_back(g)
	for d in columns.keys():
		var col : Array = columns[d]
		col.sort_custom(func(a, b): return a.position.y < b.position.y)
		var y := -0.5 * (col.size() - 1) * 220.0
		for g in col:
			g.position = Vector2(-300.0 * d, y)
			y += 220.0
	return { layered=columns.size() }

func cmd_render_node(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	var gen = _get_gen(graph, p.get("node", ""))
	if _is_err(gen): return gen
	var defs : Array = gen.get_output_defs()
	if defs.is_empty():
		return _err("node '%s' has no outputs; to view a material use preview_material" % gen.name)
	var out = _resolve_port(defs, p.get("output", 0), "output")
	if _is_err(out): return out
	var size := clampi(int(p.get("size", 512)), 16, 4096)
	var path := str(p.get("path", ""))
	if path == "":
		path = _tmp_dir().path_join("%s_%d.png" % [gen.name, out])
	DirAccess.make_dir_recursive_absolute(path.get_base_dir())
	var image : Image = await gen.render_output(int(out), Vector2i(size, size))
	if image == null or image.is_empty():
		return _err("render failed (check the bridge log for shader errors)")
	if image.get_format() != Image.FORMAT_RGBA8:
		image.convert(Image.FORMAT_RGBA8)
	var e := image.save_png(path)
	if e != OK:
		return _err("could not write " + path)
	return { path=path, size=size, output=out, output_type=defs[int(out)].get("type", "") }

func cmd_list_export_profiles(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	var mat = _material_node(graph)
	if mat == null:
		return _err("graph has no Material node")
	return mat.get_export_profiles()

func cmd_export_material(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	var mat = _material_node(graph)
	if mat == null:
		return _err("graph has no Material node")
	var profile := str(p.get("profile", PREVIEW_PROFILE))
	var profiles : Array = mat.get_export_profiles()
	if profiles.find(profile) == -1:
		return _err("unknown profile '%s'. Available: %s" % [profile, ", ".join(profiles)])
	var out_dir := str(p.get("output_dir", ""))
	if out_dir == "":
		return _err("output_dir is required")
	var name := str(p.get("name", "material"))
	var size := int(p.get("size", 0))
	DirAccess.make_dir_recursive_absolute(out_dir)
	var before := _list_files(out_dir)
	await mat.export_material(out_dir.path_join(name), profile, size, true)
	var files := []
	for f in _list_files(out_dir):
		if f.get_file().begins_with(name):
			files.push_back(f)
	return { profile=profile, files=files, new_files=files.filter(func(f): return not before.has(f)) }

func _list_files(dir_path : String) -> Array:
	var rv := []
	var dir := DirAccess.open(dir_path)
	if dir == null:
		return rv
	for f in dir.get_files():
		rv.push_back(dir_path.path_join(f))
	return rv

func cmd_preview_material(p : Dictionary):
	var graph = _get_graph(p)
	if _is_err(graph): return graph
	var mat = _material_node(graph)
	if mat == null:
		return _err("graph has no Material node")
	var tex_size := clampi(int(p.get("texture_size", 512)), 64, 2048)
	var size := clampi(int(p.get("size", 512)), 128, 2048)
	var dir := _tmp_dir()
	await mat.export_material(dir.path_join("m"), PREVIEW_PROFILE, tex_size, true)
	var maps := {}
	for k in [ "albedo", "orm", "normal", "heightmap", "emission" ]:
		var f := dir.path_join("m_%s.png" % k)
		if FileAccess.file_exists(f):
			var img := Image.load_from_file(f)
			if img != null:
				maps[k] = img
	var material := _build_standard_material(mat, maps)
	var mesh := str(p.get("mesh", "sphere"))
	var image : Image = await _render_3d(material, mesh, size, float(p.get("uv_scale", 1.0)))
	var path := str(p.get("path", ""))
	if path == "":
		path = dir.path_join("preview_%s.png" % mesh)
	DirAccess.make_dir_recursive_absolute(path.get_base_dir())
	image.save_png(path)
	var rv := { path=path, mesh=mesh, maps={} }
	# Also give a flat contact sheet of the channel maps for close inspection.
	if bool(p.get("channel_sheet", true)) and not maps.is_empty():
		var cell := 256
		var sheet := Image.create(cell * maps.size(), cell, false, Image.FORMAT_RGBA8)
		var i := 0
		var order := []
		for k in maps.keys():
			var m : Image = maps[k].duplicate()
			m.convert(Image.FORMAT_RGBA8)
			m.resize(cell, cell, Image.INTERPOLATE_BILINEAR)
			sheet.blit_rect(m, Rect2i(0, 0, cell, cell), Vector2i(i * cell, 0))
			order.push_back(k)
			i += 1
		var sheet_path := path.get_basename() + "_channels.png"
		sheet.save_png(sheet_path)
		rv["channel_sheet"] = sheet_path
		rv["channel_order"] = order
	for k in maps.keys():
		rv.maps[k] = dir.path_join("m_%s.png" % k)
	return rv

func _build_standard_material(mat : MMGenBase, maps : Dictionary) -> StandardMaterial3D:
	var m := StandardMaterial3D.new()
	var albedo_color = mat.get_parameter("albedo_color") if mat.get_parameter_def("albedo_color").size() > 0 else Color.WHITE
	m.albedo_color = albedo_color if albedo_color is Color else Color.WHITE
	if maps.has("albedo"):
		m.albedo_texture = ImageTexture.create_from_image(maps.albedo)
	if maps.has("orm"):
		var orm := ImageTexture.create_from_image(maps.orm)
		m.ao_enabled = true
		m.ao_texture = orm
		m.ao_texture_channel = BaseMaterial3D.TEXTURE_CHANNEL_RED
		m.roughness_texture = orm
		m.roughness_texture_channel = BaseMaterial3D.TEXTURE_CHANNEL_GREEN
		m.metallic_texture = orm
		m.metallic_texture_channel = BaseMaterial3D.TEXTURE_CHANNEL_BLUE
		m.metallic = 1.0
		m.roughness = 1.0
	else:
		m.metallic = _num(mat, "metallic", 0.0)
		m.roughness = _num(mat, "roughness", 1.0)
	if maps.has("normal"):
		m.normal_enabled = true
		m.normal_texture = ImageTexture.create_from_image(maps.normal)
		m.normal_scale = _num(mat, "normal", 1.0)
	if maps.has("emission"):
		m.emission_enabled = true
		m.emission_texture = ImageTexture.create_from_image(maps.emission)
		m.emission_energy_multiplier = _num(mat, "emission_energy", 1.0)
	if maps.has("heightmap") and _num(mat, "depth_scale", 0.0) > 0.0:
		m.heightmap_enabled = true
		m.heightmap_texture = ImageTexture.create_from_image(maps.heightmap)
		m.heightmap_scale = _num(mat, "depth_scale", 0.0) * 5.0
		m.heightmap_flip_texture = true
	return m

func _num(gen : MMGenBase, n : String, default : float) -> float:
	if gen.get_parameter_def(n).is_empty():
		return default
	var v = gen.get_parameter(n)
	return float(v) if (v is float or v is int) else default

func _render_3d(material : Material, mesh_kind : String, size : int, uv_scale : float) -> Image:
	if preview_viewport == null:
		preview_viewport = SubViewport.new()
		preview_viewport.own_world_3d = true
		preview_viewport.transparent_bg = false
		preview_viewport.msaa_3d = Viewport.MSAA_4X
		add_child(preview_viewport)
		var env := WorldEnvironment.new()
		var e := Environment.new()
		var sky := Sky.new()
		var sky_mat := ProceduralSkyMaterial.new()
		sky_mat.sky_top_color = Color(0.35, 0.42, 0.55)
		sky_mat.sky_horizon_color = Color(0.65, 0.65, 0.68)
		sky_mat.ground_bottom_color = Color(0.12, 0.11, 0.1)
		sky_mat.ground_horizon_color = Color(0.45, 0.43, 0.42)
		sky.sky_material = sky_mat
		e.background_mode = Environment.BG_COLOR
		e.background_color = Color(0.16, 0.16, 0.18)
		e.sky = sky
		e.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
		e.reflected_light_source = Environment.REFLECTION_SOURCE_SKY
		e.tonemap_mode = Environment.TONE_MAPPER_FILMIC
		env.environment = e
		preview_viewport.add_child(env)
		var light := DirectionalLight3D.new()
		light.rotation_degrees = Vector3(-40, -35, 0)
		light.light_energy = 1.6
		light.shadow_enabled = true
		preview_viewport.add_child(light)
		var cam := Camera3D.new()
		cam.name = "Camera"
		cam.fov = 35
		preview_viewport.add_child(cam)
		var mi := MeshInstance3D.new()
		mi.name = "Mesh"
		preview_viewport.add_child(mi)
	preview_viewport.size = Vector2i(size, size)
	var mi : MeshInstance3D = preview_viewport.get_node("Mesh")
	var cam : Camera3D = preview_viewport.get_node("Camera")
	var mesh : Mesh
	match mesh_kind:
		"cube":
			var b := BoxMesh.new()
			b.size = Vector3(1.4, 1.4, 1.4)
			mesh = b
			cam.position = Vector3(2.6, 2.0, 3.2)
		"plane":
			var pl := PlaneMesh.new()
			pl.size = Vector2(2, 2)
			mesh = pl
			cam.position = Vector3(0, 2.6, 2.2)
		"cylinder":
			var cy := CylinderMesh.new()
			cy.height = 2.0
			mesh = cy
			cam.position = Vector3(0, 1.4, 4.2)
		_:
			var s := SphereMesh.new()
			s.radius = 1.0
			s.height = 2.0
			s.radial_segments = 128
			s.rings = 64
			mesh = s
			cam.position = Vector3(0, 0.6, 3.9)
	mi.mesh = mesh
	if material is StandardMaterial3D:
		(material as StandardMaterial3D).uv1_scale = Vector3(uv_scale, uv_scale, uv_scale)
	mi.material_override = material
	cam.look_at(Vector3.ZERO)
	preview_viewport.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	for i in 4:
		await RenderingServer.frame_post_draw
	var img := preview_viewport.get_texture().get_image()
	preview_viewport.render_target_update_mode = SubViewport.UPDATE_DISABLED
	return img

func cmd_quit(_p : Dictionary):
	get_tree().call_deferred("quit")
	return { quitting=true }
