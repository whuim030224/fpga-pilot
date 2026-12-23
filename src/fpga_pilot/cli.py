"""CLI entrypoint for FPGA-Pilot (`doctor`, `serve`, `api`, `bridge-cmd`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from fpga_pilot.api_server import create_api_app
from fpga_pilot.config import PilotConfig
from fpga_pilot.core.serial_monitor import list_serial_ports
from fpga_pilot.core.service import FpgaPilotService
from fpga_pilot.mcp_server import create_mcp_server


def _cmd_doctor(cfg: PilotConfig) -> int:
    svc = FpgaPilotService(cfg)
    status = svc.get_environment_status()
    payload = status.model_dump()
    payload["serial_ports"] = list_serial_ports()
    payload["tcl_bridge_script"] = cfg.tcl_bridge_script.as_posix()
    payload["tcl_bridge_script_exists"] = cfg.tcl_bridge_script.exists()
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


def _cmd_bridge(cfg: PilotConfig) -> int:
    script = cfg.tcl_bridge_script.resolve().as_posix()
    exe = cfg.resolved_vivado_exe() or "vivado"
    print("=== 1) Vivado GUI Live Mode (paste in Vivado Tcl Console) ===")
    print(f"source {script}")
    print()
    print("=== 2) Vivado Headless Persistent Mode (run in terminal) ===")
    print(f'"{exe}" -mode tcl -nojournal -source "{script}" -tclargs --port {cfg.tcl_port} --headless')
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fpga-pilot", description="FPGA-Pilot CLI & MCP Server")
    parser.add_argument("--backend", choices=["auto", "vivado", "mock"], default=None)
    parser.add_argument("--workspace", default=None)
    parser.add_argument("--vivado-path", default=None)
    parser.add_argument("--tcl-port", type=int, default=None)

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="Inspect Vivado, fast-loop sim tools, board profiles, and COM ports.")
    sub.add_parser("bridge-cmd", help="Print commands to launch Vivado GUI or Headless Tcl bridge.")

    p_serve = sub.add_parser("serve", help="Start the FPGA-Pilot MCP Server.")
    p_serve.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8766)

    p_api = sub.add_parser("api", help="Start the platform-ready HTTP/JSON REST API server.")
    p_api.add_argument("--host", default="127.0.0.1")
    p_api.add_argument("--port", type=int, default=8765)

    args = parser.parse_args(argv)
    cfg_kwargs: dict[str, Any] = {}
    if args.backend:
        cfg_kwargs["backend"] = args.backend
    if args.workspace:
        cfg_kwargs["workspace_root"] = Path(args.workspace).resolve()
    if args.vivado_path:
        cfg_kwargs["vivado_path"] = args.vivado_path
    if args.tcl_port:
        cfg_kwargs["tcl_port"] = args.tcl_port

    cfg = PilotConfig(**cfg_kwargs)

    if args.command == "doctor":
        return _cmd_doctor(cfg)
    if args.command == "bridge-cmd":
        return _cmd_bridge(cfg)
    if args.command == "serve":
        svc = FpgaPilotService(cfg)
        mcp, _ = create_mcp_server(svc)
        if args.transport == "streamable-http":
            import uvicorn

            uvicorn.run(mcp.streamable_http_app(), host=args.host, port=args.port)
        else:
            mcp.run(transport="stdio")
        return 0
    if args.command == "api":
        import uvicorn

        svc = FpgaPilotService(cfg)
        app = create_api_app(svc)
        uvicorn.run(app, host=args.host, port=args.port)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
