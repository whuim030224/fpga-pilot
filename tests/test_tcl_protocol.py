"""End-to-end TCP protocol tests for VivadoTclClient and vivado_bridge.tcl integrity."""

from __future__ import annotations

import socketserver
import threading
from pathlib import Path

from fpga_pilot.backends.tcl_client import VivadoTclClient
from fpga_pilot.backends.vivado import VivadoBackend
from fpga_pilot.config import PilotConfig


class _MockTclBridgeHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        raw = self.rfile.readline().decode("utf-8").strip()
        if not raw:
            return
        parts = raw.split(" ", 2)
        op, req_id = parts[0], parts[1]
        arg = parts[2] if len(parts) >= 3 else ""

        def send(status: str, text: str) -> None:
            enc = text.encode("utf-8").hex()
            self.wfile.write(f"{status} {req_id} {enc}\n".encode("utf-8"))
            self.wfile.flush()

        if op == "PING":
            send("OK", "PONG")
        elif op == "INFO":
            send("OK", "version=2024.2;project=demo;port=9999")
        elif op == "EXEC":
            script = bytes.fromhex(arg).decode("utf-8")
            if "trigger_error" in script:
                send("ERR", "invalid command name \"trigger_error\"")
            else:
                send("OK", f"ECHO:{script}")
        elif op == "SHUTDOWN":
            send("OK", "SHUTTING_DOWN")


class _ThreadedTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True


def test_tcl_client_hex_protocol_roundtrip() -> None:
    server = _ThreadedTCPServer(("127.0.0.1", 0), _MockTclBridgeHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = VivadoTclClient(host="127.0.0.1", port=port, timeout_sec=5.0)
        assert client.ping() is True
        info = client.info()
        assert info["version"] == "2024.2"
        assert info["project"] == "demo"

        # Verify multiline Tcl with Windows paths, quotes, braces, and Unicode survives intact
        tricky_tcl = 'set p "F:\\fpga\\测试\\top.sv"\nset_property -dict {PACKAGE_PIN E3} [get_ports {clk}]'
        res = client.execute(tricky_tcl)
        assert res.success is True
        assert res.output == f"ECHO:{tricky_tcl}"

        err_res = client.execute("trigger_error")
        assert err_res.success is False
        assert "invalid command name" in (err_res.error or "")

        assert client.shutdown() is True
    finally:
        server.shutdown()
        server.server_close()


def test_vivado_backend_blocks_unsafe_tcl(tmp_path: Path) -> None:
    cfg = PilotConfig(workspace_root=tmp_path, backend="vivado", allow_unsafe_tcl=False)
    backend = VivadoBackend(cfg)
    res = backend.run_tcl("exec rm -rf /tmp/foo")
    assert res.success is False
    assert res.mode == "blocked"
    assert "Blocked potentially unsafe Tcl" in (res.error or "")


def test_vivado_bridge_tcl_script_sanity() -> None:
    tcl_path = Path(__file__).resolve().parents[1] / "tcl" / "vivado_bridge.tcl"
    text = tcl_path.read_text(encoding="utf-8")
    assert "package require json" not in text
    assert "proc ::fpga_pilot::start" in text
    assert "proc ::fpga_pilot::handle_readable" in text
    assert "-myaddr 127.0.0.1" in text
    # Verify balanced curly braces
    assert text.count("{") == text.count("}")
