"""Full closed-loop lifecycle tests for FpgaPilotService, sandbox, and async jobs."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from fpga_pilot.config import PilotConfig
from fpga_pilot.core.sandbox import SandboxViolationError
from fpga_pilot.core.service import FpgaPilotService


DEMO_ROOT = Path(__file__).resolve().parents[1] / "examples" / "led_blink_demo"


def test_full_closed_loop_flow_mock_backend(tmp_path: Path) -> None:
    cfg = PilotConfig(workspace_root=tmp_path, backend="mock")
    svc = FpgaPilotService(cfg)

    status = svc.get_environment_status()
    assert status.active_backend == "mock"
    assert status.boards_loaded >= 4

    proj = svc.create_project(name="led_demo", board_id="arty_a7_35t")
    assert proj.part == "xc7a35ticsg324-1L"
    assert Path(proj.xpr_path).exists()

    # Write RTL, TB, XDC into project
    svc.write_hdl_file(
        relative_path="projects/led_demo/rtl/led_blink.sv",
        content=(DEMO_ROOT / "rtl" / "led_blink.sv").read_text(encoding="utf-8"),
        set_as_top=True,
        top_module="led_blink",
    )
    svc.write_hdl_file(
        relative_path="projects/led_demo/tb/tb_led_blink.sv",
        content=(DEMO_ROOT / "tb" / "tb_led_blink.sv").read_text(encoding="utf-8"),
        set_as_top=True,
        top_module="tb_led_blink",
    )
    svc.write_hdl_file(
        relative_path="projects/led_demo/constr/arty_a7_35t.xdc",
        content=(DEMO_ROOT / "constr" / "arty_a7_35t.xdc").read_text(encoding="utf-8"),
    )

    # 1. Lint
    lint_res = svc.lint_rtl()
    assert lint_res.passed

    # 2. XDC safety validation
    xdc_res = svc.validate_xdc()
    assert xdc_res.valid
    assert xdc_res.error_count == 0

    # 3. Simulation
    sim_job = svc.run_simulation(wait=True)
    assert sim_job.status == "succeeded"
    assert sim_job.result is not None
    assert sim_job.result["passed"] is True

    # 4. Async synthesis + polling
    synth_job = svc.run_synthesis(wait=False)
    for _ in range(40):
        polled = svc.get_job_status(synth_job.job_id)
        if polled.status in ("succeeded", "failed"):
            break
        time.sleep(0.05)
    assert polled.status == "succeeded"

    # 5. Implementation + bitstream
    impl_job = svc.run_implementation(generate_bitstream=True, wait=True)
    assert impl_job.status == "succeeded"
    assert impl_job.result is not None
    assert impl_job.result["bitstream_path"] is not None

    # 6. Structured timing, utilization, and DRC reports
    timing = svc.get_timing_report(stage="impl")
    assert timing.timing_met is True
    assert timing.wns_ns is not None and timing.wns_ns > 0

    util = svc.get_utilization_report(stage="impl")
    assert any(m.resource == "LUT" for m in util.metrics)

    drc = svc.get_drc_and_log_summary()
    assert drc.error_count == 0

    # 7. Hardware write safety guardrail
    blocked_prog = svc.program_fpga(action="program", confirm_hardware_write=False)
    assert blocked_prog.success is False
    assert "SAFETY GUARDRAIL" in blocked_prog.message

    allowed_prog = svc.program_fpga(action="program", confirm_hardware_write=True)
    assert allowed_prog.success is True


def test_sandbox_blocks_path_traversal(tmp_path: Path) -> None:
    cfg = PilotConfig(workspace_root=tmp_path, backend="mock")
    svc = FpgaPilotService(cfg)
    with pytest.raises(SandboxViolationError):
        svc.write_hdl_file(relative_path="../../escape.sv", content="module x; endmodule")


def test_timing_violation_detection_loop(tmp_path: Path) -> None:
    cfg = PilotConfig(workspace_root=tmp_path, backend="mock")
    svc = FpgaPilotService(cfg)
    svc.create_project(name="slow_dsp", board_id="arty_a7_35t")
    svc.write_hdl_file(
        relative_path="projects/slow_dsp/rtl/dsp.sv",
        content="// MOCK_TIMING_FAIL\nmodule dsp(input logic clk, output logic y); assign y = clk; endmodule\n",
        set_as_top=True,
        top_module="dsp",
    )
    svc.run_synthesis(wait=True)
    timing = svc.get_timing_report(stage="synth")
    assert timing.timing_met is False
    assert timing.wns_ns is not None and timing.wns_ns < 0
    assert len(timing.critical_paths) >= 1
    assert "pipeline" in timing.critical_paths[0].hint.lower()
