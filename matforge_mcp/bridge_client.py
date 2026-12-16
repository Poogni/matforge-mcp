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


def _log_dir() -> Path:
    d = Path(os.environ.get("MM_LOG_DIR", Path.home() / ".matforge-mcp"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _new_autosave_dir(keep: int = 10) -> Path:
    """One autosave folder per server process; older ones are pruned to the newest `keep`."""
    root = _log_dir() / "autosave"
    root.mkdir(exist_ok=True)
    olds = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
    for old in olds[: max(0, len(olds) - (keep - 1))]:
        shutil.rmtree(old, ignore_errors=True)
    d = root / time.strftime(f"%Y%m%d-%H%M%S-{os.getpid()}")
    d.mkdir(exist_ok=True)
    return d


DEFAULT_TIMEOUT = float(os.environ.get("MM_CALL_TIMEOUT", "600"))


class Bridge:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.sock: socket.socket | None = None
        self.buf = b""
        self.lock = threading.RLock()
        self.next_id = 1
        self.log_path: Path | None = None
        self.autosave_dir: Path | None = None
        self.starts = 0
        self.last_restore: dict | None = None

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
        if self.autosave_dir is None:
            self.autosave_dir = _new_autosave_dir()
        port = _free_port()
        self.log_path = _log_dir() / "bridge.log"
        if self.log_path.exists():  # keep the previous run's log (e.g. a crash) one restart longer
            try:
                os.replace(self.log_path, self.log_path.with_suffix(".log.1"))
            except OSError:
                pass
        logf = open(self.log_path, "w", encoding="utf-8", errors="replace")
        cmd = [godot, "--path", str(project), f"res://{BRIDGE_DIR_NAME}/bridge.tscn", "--",
               "--port", str(port), "--autosave-dir", str(self.autosave_dir)]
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
                self.sock = s
                self.buf = b""
                break
            except OSError as e:
                last_err = e
                time.sleep(0.5)
        if self.sock is None:
            self.close()
            raise BridgeError(f"could not connect to the bridge ({last_err}). See {self.log_path}")
        self._request("ping", 120, {})  # waits until the renderer is ready
        self.starts += 1
        log("bridge ready on port", port)
        if (self.autosave_dir / "index.json").exists():
            self.last_restore = self._request("restore_autosave", DEFAULT_TIMEOUT, {})
            if self.last_restore.get("restored"):
                log("restored graphs from autosave:", self.last_restore["restored"])

    def restart(self) -> dict:
        """Kill the engine and start a fresh one; open graphs come back from autosave."""
        with self.lock:
            self.close(force=True)
            self.ensure_started()
            return self.last_restore or {"restored": []}

    def close(self, force: bool = False) -> None:
        if self.sock is not None:
            if not force:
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
        self.buf = b""
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.wait(timeout=0.5 if force else 5)
            except subprocess.TimeoutExpired:
                _kill_tree(self.proc)
        self.proc = None

    # -- requests --------------------------------------------------------------------
    def _readline(self) -> bytes:
        while b"\n" not in self.buf:
            chunk = self.sock.recv(1 << 16)
            if not chunk:
                raise ConnectionError("bridge closed the connection")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        return line

    def _request(self, method: str, timeout: float, params: dict):
        rid = self.next_id
        self.next_id += 1
        payload = json.dumps({"id": rid, "method": method, "params": params}) + "\n"
        deadline = time.monotonic() + timeout
        self.sock.settimeout(10)
        self.sock.sendall(payload.encode("utf-8"))
        while True:
            # Answers to requests we already gave up on (timeouts) arrive here and are skipped.
            self.sock.settimeout(max(0.1, deadline - time.monotonic()))
            msg = json.loads(self._readline())
            if msg.get("id") == rid:
                break
        if "error" in msg:
            raise BridgeError(msg["error"])
        return msg.get("result")

    def call(self, method: str, timeout: float | None = None, **params):
        timeout = DEFAULT_TIMEOUT if timeout is None else timeout
        with self.lock:
            restored_note = ""
            if self.sock is None or self.proc is None or self.proc.poll() is not None:
                had_engine = self.starts > 0
                self.ensure_started()
                if had_engine and self.last_restore and self.last_restore.get("restored"):
                    restored_note = f" (engine restarted; restored graphs {self.last_restore['restored']} from autosave)"
            try:
                result = self._request(method, timeout, params)
            except socket.timeout:
                # Keep the engine and its graphs: the job is still running and later calls queue
                # behind it. Its late answer is discarded by id.
                raise BridgeError(
                    f"'{method}' did not finish within {timeout:g}s. The engine is still working on it "
                    "and all open graphs are kept; later calls will wait for it. If it seems stuck, call "
                    "restart_engine (open graphs are restored from autosave)."
                ) from None
            except (OSError, ConnectionError, ValueError) as e:
                self.close(force=True)
                raise BridgeError(
                    f"the engine stopped while running '{method}' ({e}). It restarts on the next call and "
                    f"restores open graphs from autosave ({self.autosave_dir}). Crash log: "
                    f"{self.log_path}"
                ) from None
            if restored_note and isinstance(result, dict):
                result = {**result, "note": restored_note.strip(" ()")}
            return result

    def tail_log(self, lines: int = 40) -> str:
        if not self.log_path or not self.log_path.exists():
            return ""
        text = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        noise = ("Unreferenced static string", "string_name.cpp", "Steam", "steam.gd")
        text = [t for t in text if not any(n in t for n in noise)]
        return "\n".join(text[-lines:])
