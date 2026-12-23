"""FPGA-Pilot MCP Server (compatible with both mcp 2.x MCPServer and mcp 1.x FastMCP)."""

from __future__ import annotations

import argparse
import json
from typing import Any

from fpga_pilot import __version__
from fpga_pilot.config import PilotConfig
from fpga_pilot.core.service import FpgaPilotService

try:
    from mcp.server.mcpserver import MCPServer as _MCPServerClass  # type: ignore[import-not-found]
    _MCP_MAJOR = 2
except ImportError:
    from mcp.server.fastmcp import FastMCP as _MCPServerClass  # type: ignore[import-not-found,no-redef]
    _MCP_MAJOR = 1


_SERVER_INSTRUCTIONS = """\
FPGA-Pilot gives AI coding agents end-to-end control over AMD/Xilinx Vivado and fast-loop HDL verification.
Recommended engineering workflow:
1. Call `get_environment_status` and `list_boards` first to check backend mode and target board pinouts.
2. Create or open a project (`create_project` / `open_project`).
3. Write RTL and a self-checking Testbench using `write_hdl_file`.
4. Always run fast-loop `lint_rtl` and `run_simulation` BEFORE heavy synthesis! Fix all lint/sim failures first.
5. Write XDC constraints matching the Board Profile and run `validate_xdc_constraints` to prevent voltage/pin damage.
6. Run `run_synthesis` and `run_implementation` (poll async jobs with `get_job_status`).
7. Inspect `get_timing_report`, `get_utilization_report`, and `get_drc_and_log_summary`; iterate until timing is met (WNS >= 0, WHS >= 0).
8. Verify hardware safety before `program_fpga(..., confirm_hardware_write=True)` and optionally read output via `read_uart_serial`.
"""


def create_mcp_server(service: FpgaPilotService | None = None) -> tuple[Any, FpgaPilotService]:
    """Build and configure the MCP Server instance bound to an FpgaPilotService."""
    svc = service or FpgaPilotService()

    if _MCP_MAJOR >= 2:
        mcp = _MCPServerClass(
            name="fpga-pilot",
            title="FPGA-Pilot Vivado & HDL MCP Server",
            description="AI-driven FPGA development MCP server for AMD/Xilinx Vivado, fast-loop simulation, XDC safety validation, and timing closure.",
            instructions=_SERVER_INSTRUCTIONS,
            version=__version__,
        )
    else:
        mcp = _MCPServerClass(name="fpga-pilot", instructions=_SERVER_INSTRUCTIONS)

    # ------------------------------------------------------------------
    # 1. Environment & Session Tools
    # ------------------------------------------------------------------
    @mcp.tool()
    def get_environment_status() -> dict[str, Any]:
        """Inspect active backend (vivado/mock), Vivado install path, Tcl bridge status, fast-sim tools, and workspace."""
        return svc.get_environment_status().model_dump()

    @mcp.tool()
    def connect_vivado_session(
        mode: str = "auto",
        host: str | None = None,
        port: int | None = None,
    ) -> dict[str, Any]:
        """Connect to a live Vivado GUI Tcl bridge (`mode='socket'`) or spawn persistent headless Vivado (`mode='headless'`)."""
        return svc.connect_vivado_session(mode=mode, host=host, port=port)

    @mcp.tool()
    def list_boards() -> list[dict[str, Any]]:
        """List available FPGA board profiles with part numbers, clock pins, bank voltages, and verified pinouts."""
        return [b.model_dump() for b in svc.list_boards()]

    # ------------------------------------------------------------------
    # 2. Project & Source Management Tools
    # ------------------------------------------------------------------
    @mcp.tool()
    def create_project(
        name: str,
        board_id: str | None = None,
        part: str | None = None,
        directory: str | None = None,
        force: bool = True,
    ) -> dict[str, Any]:
        """Create a new Vivado FPGA project with rtl/, tb/, constr/, reports/, and sim/ folders."""
        return svc.create_project(
            name=name,
            board_id=board_id,
            part=part,
            directory=directory,
            force=force,
        ).model_dump()

    @mcp.tool()
    def open_project(xpr_path: str) -> dict[str, Any]:
        """Open an existing Vivado `.xpr` project inside the workspace sandbox and inspect its files and run states."""
        return svc.open_project(xpr_path).model_dump()

    @mcp.tool()
    def write_hdl_file(
        relative_path: str,
        content: str,
        fileset: str = "auto",
        add_to_project: bool = True,
        set_as_top: bool = False,
        top_module: str | None = None,
    ) -> dict[str, Any]:
        """Write RTL (.v/.sv/.vhd), testbench, or constraint (.xdc) file inside workspace and optionally register it in Vivado."""
        return svc.write_hdl_file(
            relative_path=relative_path,
            content=content,
            fileset=fileset,
            add_to_project=add_to_project,
            set_as_top=set_as_top,
            top_module=top_module,
        )

    @mcp.tool()
    def read_project_file(
        path: str,
        start_line: int = 1,
        end_line: int | None = None,
    ) -> dict[str, Any]:
        """Read a source, constraint, or report file inside the workspace sandbox."""
        return svc.read_project_file(path=path, start_line=start_line, end_line=end_line)

    @mcp.tool()
    def add_project_files(
        sources: list[str] | None = None,
        sim_sources: list[str] | None = None,
        constraints: list[str] | None = None,
        top_module: str | None = None,
        sim_top: str | None = None,
    ) -> dict[str, Any]:
        """Register existing RTL, testbench, or XDC files into the active Vivado project and set top modules."""
        return svc.add_project_files(
            sources=sources,
            sim_sources=sim_sources,
            constraints=constraints,
            top_module=top_module,
            sim_top=sim_top,
        ).model_dump()

    # ------------------------------------------------------------------
    # 3. Fast-Loop Lint, Simulation & Hardware Safety Guardrails
    # ------------------------------------------------------------------
    @mcp.tool()
    def lint_rtl(
        files: list[str] | None = None,
        top_module: str | None = None,
    ) -> dict[str, Any]:
        """Run fast RTL lint checks (Verilator / Vivado xvlog / built-in RTL static checker) to catch syntax, blocking/non-blocking, and latch hazards."""
        return svc.lint_rtl(files=files, top_module=top_module).model_dump()

    @mcp.tool()
    def run_simulation(
        top_module: str | None = None,
        files: list[str] | None = None,
        runtime: str = "all",
        wait: bool = True,
    ) -> dict[str, Any]:
        """Run fast-loop behavioral simulation (iverilog / Vivado xsim / mock) and return pass/fail assertions and waveform path."""
        return svc.run_simulation(
            top_module=top_module,
            files=files,
            runtime=runtime,
            wait=wait,
        ).model_dump()

    @mcp.tool()
    def inspect_waveform(
        vcd_path: str | None = None,
        signals: list[str] | None = None,
        start_time: int | None = None,
        end_time: int | None = None,
        max_transitions: int = 40,
        render_ascii: bool = True,
        ascii_width: int = 64,
    ) -> dict[str, Any]:
        """Inspect a simulation `.vcd` waveform: returns signal transitions over a time window and an aligned ASCII timing diagram for AI timing/logic debugging."""
        return svc.inspect_waveform(
            vcd_path=vcd_path,
            signals=signals,
            start_time=start_time,
            end_time=end_time,
            max_transitions=max_transitions,
            render_ascii=render_ascii,
            ascii_width=ascii_width,
        ).model_dump()

    @mcp.tool()
    def validate_xdc_constraints(
        xdc_path: str | None = None,
        board_id: str | None = None,
    ) -> dict[str, Any]:
        """Validate an XDC constraint file against a Board Profile for pin collisions, bank VCCO voltage mismatches, and missing create_clock."""
        return svc.validate_xdc(xdc_path=xdc_path, board_id=board_id).model_dump()

    # ------------------------------------------------------------------
    # 4. Synthesis, Implementation & Async Job Management
    # ------------------------------------------------------------------
    @mcp.tool()
    def run_synthesis(
        jobs: int | None = None,
        wait: bool = False,
    ) -> dict[str, Any]:
        """Launch Vivado synthesis (`synth_1`). Runs asynchronously by default (`wait=False`); poll with `get_job_status`."""
        return svc.run_synthesis(jobs=jobs, wait=wait).model_dump()

    @mcp.tool()
    def run_implementation(
        jobs: int | None = None,
        generate_bitstream: bool = True,
        wait: bool = False,
    ) -> dict[str, Any]:
        """Launch Vivado placement, routing, and optional bitstream generation (`impl_1`). Poll async jobs with `get_job_status`."""
        return svc.run_implementation(
            jobs=jobs,
            generate_bitstream=generate_bitstream,
            wait=wait,
        ).model_dump()

    @mcp.tool()
    def get_job_status(job_id: str) -> dict[str, Any]:
        """Poll an asynchronous simulation, synthesis, or implementation job for status, progress %, log tail, and parsed results."""
        return svc.get_job_status(job_id).model_dump()

    @mcp.tool()
    def list_jobs(limit: int = 20) -> list[dict[str, Any]]:
        """List recent and currently running FPGA build/simulation jobs."""
        return [j.model_dump() for j in svc.list_jobs(limit=limit)]

    # ------------------------------------------------------------------
    # 5. High-SNR Structured Reports & Diagnostics
    # ------------------------------------------------------------------
    @mcp.tool()
    def get_timing_report(stage: str = "auto", max_paths: int = 5) -> dict[str, Any]:
        """Parse Vivado timing summary into WNS, TNS, WHS, THS, failing endpoints, and Top-N critical paths with closure hints."""
        return svc.get_timing_report(stage=stage, max_paths=max_paths).model_dump()

    @mcp.tool()
    def get_utilization_report(stage: str = "auto") -> dict[str, Any]:
        """Parse Vivado utilization report into structured LUT, FF, BRAM, DSP, IO, and BUFG counts and percentages."""
        return svc.get_utilization_report(stage=stage).model_dump()

    @mcp.tool()
    def get_drc_and_log_summary(max_warnings: int = 15) -> dict[str, Any]:
        """Compress Vivado run logs and DRC reports into deduplicated Errors, Critical Warnings, and actionable fix suggestions."""
        return svc.get_drc_and_log_summary(max_warnings=max_warnings).model_dump()

    # ------------------------------------------------------------------
    # 6. Hardware Bring-up, Serial Monitor & Controlled Tcl Escape Hatch
    # ------------------------------------------------------------------
    @mcp.tool()
    def program_fpga(
        action: str = "scan",
        bitstream_path: str | None = None,
        target_name: str | None = None,
        confirm_hardware_write: bool = False,
    ) -> dict[str, Any]:
        """Scan JTAG hardware targets (`action='scan'`) or program a `.bit` bitstream (`action='program'`, requires `confirm_hardware_write=True`)."""
        return svc.program_fpga(
            action=action,
            bitstream_path=bitstream_path,
            target_name=target_name,
            confirm_hardware_write=confirm_hardware_write,
        ).model_dump()

    @mcp.tool()
    def read_uart_serial(
        action: str = "list",
        port: str | None = None,
        baudrate: int = 115200,
        duration_sec: float = 2.0,
        send_text: str | None = None,
    ) -> dict[str, Any]:
        """List serial/COM ports (`action='list'`) or capture UART output (`action='capture'`) to verify live FPGA board behavior."""
        return svc.read_uart_serial(
            action=action,
            port=port,
            baudrate=baudrate,
            duration_sec=duration_sec,
            send_text=send_text,
        )

    @mcp.tool()
    def run_vivado_tcl(command: str) -> dict[str, Any]:
        """Controlled escape hatch to execute custom Vivado Tcl commands (e.g., IP catalog, Block Design, ILA queries)."""
        return svc.run_vivado_tcl(command).model_dump()

    # ------------------------------------------------------------------
    # MCP Resources (Context Snapshots)
    # ------------------------------------------------------------------
    @mcp.resource("fpga://status", mime_type="application/json")
    def resource_status() -> str:
        """Current FPGA-Pilot environment and backend status."""
        return svc.get_environment_status().model_dump_json(indent=2)

    @mcp.resource("fpga://boards", mime_type="application/json")
    def resource_boards() -> str:
        """All loaded FPGA Board Profiles."""
        return json.dumps([b.model_dump() for b in svc.list_boards()], indent=2)

    @mcp.resource("fpga://project/current", mime_type="application/json")
    def resource_current_project() -> str:
        """Active FPGA project state and file inventory."""
        proj = svc.get_active_project()
        return proj.model_dump_json(indent=2) if proj else json.dumps({"active_project": None}, indent=2)

    @mcp.resource("fpga://jobs", mime_type="application/json")
    def resource_jobs() -> str:
        """Recent background synthesis, implementation, and simulation jobs."""
        return json.dumps([j.model_dump() for j in svc.list_jobs()], indent=2)

    # ------------------------------------------------------------------
    # MCP Prompts (Built-in Expert Workflows)
    # ------------------------------------------------------------------
    @mcp.prompt()
    def design_fpga_module(spec: str, board_id: str = "arty_a7_35t") -> str:
        """Generate an end-to-end Vivado FPGA design workflow prompt for a hardware specification."""
        return (
            f"Design, verify, and implement the following FPGA module targeting board `{board_id}`:\n\n"
            f"{spec}\n\n"
            "Follow the closed-loop FPGA-Pilot SOP:\n"
            "1. Inspect `get_environment_status` and `list_boards`.\n"
            "2. Create project and write clean, synthesizable SystemVerilog RTL + self-checking Testbench.\n"
            "3. Run `lint_rtl` and `run_simulation` until 0 errors and all assertions PASS.\n"
            "4. Generate board-accurate XDC constraints and verify with `validate_xdc_constraints`.\n"
            "5. Run `run_synthesis` and `run_implementation`, then report WNS/WHS, resource utilization, and DRC status."
        )

    @mcp.prompt()
    def close_timing_violation(target_wns_ns: float = 0.0) -> str:
        """Iterative Vivado timing closure prompt."""
        return (
            f"Run timing closure on the active FPGA project until WNS >= {target_wns_ns} ns and WHS >= 0 ns:\n"
            "1. Call `get_timing_report` and `get_utilization_report`.\n"
            "2. Identify the worst critical paths (source/dest flops, logic levels, routing vs logic delay).\n"
            "3. Propose and apply minimal RTL pipelining / retiming or missing false-path/multicycle constraints.\n"
            "4. Re-run `lint_rtl`, `run_simulation` (ensure latency change preserves testbench contract), and `run_synthesis` / `run_implementation`.\n"
            "5. Summarize before/after WNS, TNS, LUT/FF delta."
        )

    @mcp.prompt()
    def audit_rtl_and_xdc() -> str:
        """Pre-tapeout / pre-bitstream RTL & XDC hardware safety audit prompt."""
        return (
            "Perform a comprehensive hardware safety & quality audit on the active project:\n"
            "1. Run `lint_rtl` on all RTL files (check latches, blocking/non-blocking misuse, reset polarity).\n"
            "2. Run `validate_xdc_constraints` against the board profile (verify VCCO bank voltages, pin collisions, and create_clock).\n"
            "3. Run `get_drc_and_log_summary` and classify every ERROR / CRITICAL WARNING.\n"
            "4. Produce a concise Go/No-Go checklist before programming the physical FPGA."
        )

    return mcp, svc


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the FPGA-Pilot MCP Server.")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--backend", choices=["auto", "vivado", "mock"], default=None)
    parser.add_argument("--workspace", default=None)
    args = parser.parse_args(argv)

    cfg_kwargs: dict[str, Any] = {}
    if args.backend:
        cfg_kwargs["backend"] = args.backend
    if args.workspace:
        cfg_kwargs["workspace_root"] = args.workspace
    cfg = PilotConfig(**cfg_kwargs)
    svc = FpgaPilotService(cfg)
    mcp, _ = create_mcp_server(svc)

    if args.transport == "streamable-http":
        import uvicorn

        app = mcp.streamable_http_app()
        uvicorn.run(app, host=args.host, port=args.port)
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
