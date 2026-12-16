"""Starts the Godot bridge (Material Maker without its UI) and talks to it over loopback TCP."""

from __future__ import annotations

import filecmp
import glob
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

BRIDGE_SRC = Path(__file__).parent / "bridge"
BRIDGE_DIR_NAME = "mcp_bridge"


class BridgeError(RuntimeError):
    pass


def log(*args) -> None:
    # stdout belongs to the MCP protocol: diagnostics go to stderr only.
    print("[matforge-mcp]", *args, file=sys.stderr, flush=True)


def find_godot() -> str:
    env = os.environ.get("MM_GODOT")
    if env:
        return env
    found = shutil.which("godot") or shutil.which("godot4")
    if found:
        return found
    home = Path.home()
    patterns = [
        str(home / "Desktop" / "**" / "Godot_v4*_console.exe"),
        str(home / "Downloads" / "**" / "Godot_v4*_console.exe"),
        r"C:\Program Files\Godot*\**\Godot_v4*_console.exe",
    ]
    for pat in patterns:
        hits = sorted(glob.glob(pat, recursive=True), reverse=True)
        if hits:
            return hits[0]
    raise BridgeError(
        "Godot 4 not found. Set MM_GODOT to the Godot 4.x *console* executable "
        "(the version Material Maker's project.godot targets)."
    )


def find_project() -> Path:
    env = os.environ.get("MM_PROJECT")
    if not env:
        raise BridgeError(
            "Set MM_PROJECT to your Material Maker source checkout "
            "(run `matforge-mcp setup <dir>` to create one)."
        )
    p = Path(env)
    if not (p / "project.godot").exists():
        raise BridgeError(f"MM_PROJECT={p} does not contain project.godot")
    return p


def install_bridge(project: Path) -> None:
    dst = project / BRIDGE_DIR_NAME
    dst.mkdir(exist_ok=True)
    for f in BRIDGE_SRC.iterdir():
        if f.suffix in (".gd", ".tscn"):
            target = dst / f.name
            if not target.exists() or not filecmp.cmp(f, target, shallow=False):
                shutil.copyfile(f, target)


def import_project(godot: str, project: Path, timeout: float = 900) -> None:
    log("importing Material Maker project (first run only, ~1 min)...")
    subprocess.run(
        [godot, "--headless", "--path", str(project), "--import"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
        timeout=timeout, creationflags=_no_window(),
    )


def _no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _kill_tree(proc: subprocess.Popen) -> None:
    # The *_console.exe launcher starts the real Godot as a child: kill the whole tree.
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=_no_window())
    else:
        proc.kill()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Bridge:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.sock: socket.socket | None = None
        self.reader = None
        self.lock = threading.RLock()
        self.next_id = 1
        self.log_path: Path | None = None

    # -- lifecycle -----------------------------------------------------------------
    def ensure_started(self) -> None:
        if self.proc is not None and self.proc.poll() is None and self.sock is not None:
            return
        self.close()
        godot = find_godot()
        project = find_project()
        install_bridge(project)
        if not (project / ".godot" / "global_script_class_cache.cfg").exists():
            import_project(godot, project)
        port = _free_port()
        log_dir = Path(os.environ.get("MM_LOG_DIR", Path.home() / ".matforge-mcp"))
        log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = log_dir / "bridge.log"
        logf = open(self.log_path, "w", encoding="utf-8", errors="replace")
        cmd = [godot, "--path", str(project), f"res://{BRIDGE_DIR_NAME}/bridge.tscn", "--", "--port", str(port)]
        log("starting", " ".join(cmd))
        self.proc = subprocess.Popen(
            cmd, stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            cwd=str(project), creationflags=_no_window(),
        )
        deadline = time.time() + float(os.environ.get("MM_START_TIMEOUT", "120"))
        last_err = None
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise BridgeError(f"Godot exited during startup (code {self.proc.returncode}). See {self.log_path}")
            try:
                s = socket.create_connection(("127.0.0.1", port), timeout=2)
                s.settimeout(None)
                self.sock = s
                self.reader = s.makefile("r", encoding="utf-8", newline="\n")
                break
            except OSError as e:
                last_err = e
                time.sleep(0.5)
        if self.sock is None:
            self.close()
            raise BridgeError(f"could not connect to the bridge ({last_err}). See {self.log_path}")
        self.call("ping", timeout=120)  # waits until the renderer is ready
        log("bridge ready on port", port)

    def close(self) -> None:
        if self.sock is not None:
            try:  # ask the bridge to exit cleanly
                self.sock.settimeout(2)
                self.sock.sendall(b'{"id": 0, "method": "quit", "params": {}}\n')
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None
        self.reader = None
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                _kill_tree(self.proc)
        self.proc = None

    # -- requests --------------------------------------------------------------------
    def call(self, method: str, timeout: float = 300, **params):
        with self.lock:
            if method != "ping" or self.sock is None:
                self.ensure_started()
            rid = self.next_id
            self.next_id += 1
            payload = json.dumps({"id": rid, "method": method, "params": params}) + "\n"
            try:
                self.sock.settimeout(timeout)
                self.sock.sendall(payload.encode("utf-8"))
                while True:
                    line = self.reader.readline()
                    if not line:
                        raise BridgeError(f"bridge closed the connection. See {self.log_path}")
                    msg = json.loads(line)
                    if msg.get("id") == rid:
                        break
            except (OSError, socket.timeout) as e:
                self.close()
                raise BridgeError(f"bridge did not answer '{method}' ({e}); it was restarted, in-memory graphs are lost. See {self.log_path}")
            if "error" in msg:
                raise BridgeError(msg["error"])
            return msg.get("result")

    def tail_log(self, lines: int = 40) -> str:
        if not self.log_path or not self.log_path.exists():
            return ""
        text = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        noise = ("Unreferenced static string", "string_name.cpp", "Steam", "steam.gd")
        text = [t for t in text if not any(n in t for n in noise)]
        return "\n".join(text[-lines:])
