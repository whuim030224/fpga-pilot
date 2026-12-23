"""Tests for the platform-ready Starlette HTTP/JSON REST API."""

from __future__ import annotations

from pathlib import Path

from starlette.testclient import TestClient

from fpga_pilot.api_server import create_api_app
from fpga_pilot.config import PilotConfig
from fpga_pilot.core.service import FpgaPilotService


def test_platform_api_end_to_end(tmp_path: Path) -> None:
    cfg = PilotConfig(workspace_root=tmp_path, backend="mock")
    svc = FpgaPilotService(cfg)
    app = create_api_app(svc)
    client = TestClient(app)

    r_health = client.get("/api/v1/health")
    assert r_health.status_code == 200
    assert r_health.json()["ok"] is True

    r_boards = client.get("/api/v1/boards")
    assert r_boards.status_code == 200
    assert len(r_boards.json()["boards"]) >= 4

    r_create = client.post("/api/v1/projects", json={"name": "web_demo", "board_id": "pynq_z2"})
    assert r_create.status_code == 201
    assert r_create.json()["part"] == "xc7z020clg400-1"

    r_write = client.post(
        "/api/v1/files",
        json={
            "relative_path": "projects/web_demo/rtl/top.sv",
            "content": "module top(input logic clk, output logic y); always_ff @(posedge clk) y <= ~y; endmodule\n",
            "set_as_top": True,
            "top_module": "top",
        },
    )
    assert r_write.status_code == 200
    assert r_write.json()["registered_in_project"] is True

    r_lint = client.post("/api/v1/lint", json={})
    assert r_lint.status_code == 200
    assert r_lint.json()["passed"] is True

    r_synth = client.post("/api/v1/runs/synthesis", json={"wait": True})
    assert r_synth.status_code == 200
    assert r_synth.json()["status"] == "succeeded"

    r_timing = client.get("/api/v1/reports/timing")
    assert r_timing.status_code == 200
    assert r_timing.json()["timing_met"] is True
