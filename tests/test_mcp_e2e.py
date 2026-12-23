"""End-to-end tests exercising the MCPServer tool, resource, and prompt interfaces."""

from __future__ import annotations

import json
from pathlib import Path

import anyio

from fpga_pilot.config import PilotConfig
from fpga_pilot.core.service import FpgaPilotService
from fpga_pilot.mcp_server import create_mcp_server


def test_mcp_server_tools_resources_and_calls(tmp_path: Path) -> None:
    cfg = PilotConfig(workspace_root=tmp_path, backend="mock")
    svc = FpgaPilotService(cfg)
    mcp, _ = create_mcp_server(svc)

    async def _run() -> None:
        tools = await mcp.list_tools()
        tool_names = {t.name for t in tools}
        expected = {
            "get_environment_status",
            "connect_vivado_session",
            "list_boards",
            "create_project",
            "open_project",
            "write_hdl_file",
            "read_project_file",
            "add_project_files",
            "lint_rtl",
            "run_simulation",
            "inspect_waveform",
            "validate_xdc_constraints",
            "run_synthesis",
            "run_implementation",
            "get_job_status",
            "list_jobs",
            "get_timing_report",
            "get_utilization_report",
            "get_drc_and_log_summary",
            "program_fpga",
            "read_uart_serial",
            "run_vivado_tcl",
        }
        assert expected.issubset(tool_names)

        resources = await mcp.list_resources()
        uris = {str(r.uri) for r in resources}
        assert "fpga://status" in uris
        assert "fpga://boards" in uris

        prompts = await mcp.list_prompts()
        prompt_names = {p.name for p in prompts}
        assert {"design_fpga_module", "close_timing_violation", "audit_rtl_and_xdc"}.issubset(prompt_names)

        # Invoke tools directly via MCP server dispatcher
        res = await mcp.call_tool("create_project", {"name": "mcp_demo", "board_id": "basys3"})
        # Handle both mcp 2.x (CallToolResult) and mcp 1.x (tuple / content list)
        if hasattr(res, "structured_content") and res.structured_content:
            assert res.structured_content["part"] == "xc7a35tcpg236-1"
        elif hasattr(res, "content"):
            payload = json.loads(res.content[0].text)
            assert payload["part"] == "xc7a35tcpg236-1"
        elif isinstance(res, tuple):
            assert res[1]["part"] == "xc7a35tcpg236-1"
        else:
            payload = json.loads(res[0].text)
            assert payload["part"] == "xc7a35tcpg236-1"

        res_status = await mcp.read_resource("fpga://status")
        assert "mock" in str(res_status)

    anyio.run(_run)
