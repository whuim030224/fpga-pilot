"""Unit tests for Vivado timing, utilization, DRC/log parsers, and built-in RTL linter."""

from pathlib import Path

from fpga_pilot.core.parsers import (
    parse_timing_summary,
    parse_utilization_report,
    parse_vivado_log_and_drc,
    static_lint_hdl,
)


SAMPLE_TIMING_VIOLATED = """\
------------------------------------------------------------------------------------------------
| Design Timing Summary
| ---------------------
------------------------------------------------------------------------------------------------

    WNS(ns)      TNS(ns)  TNS Failing Endpoints  TNS Total Endpoints      WHS(ns)      THS(ns)  THS Failing Endpoints  THS Total Endpoints     WPWS(ns)     TPWS(ns)  TPWS Failing Endpoints  TPWS Total Endpoints
    -------      -------  ---------------------  -------------------      -------      -------  ---------------------  -------------------     --------     --------  ----------------------  --------------------
     -0.842       -4.120                      6                  512        0.088        0.000                      0                  512        3.250        0.000                       0                   128

Timing constraints are not met.

Max Delay Paths
--------------------------------------------------------------------------------------
Slack (VIOLATED) :        -0.842ns  (required time - arrival time)
  Source:                 u_alu/a_reg[0]/C
  Destination:            u_alu/res_reg[31]/D
  Path Group:             sys_clk
  Requirement:            10.000ns
  Data Path Delay:        10.710ns
  Logic Levels:           10  (CARRY4=6 LUT6=4)
"""

SAMPLE_UTIL = """\
+-------------------------+-------+-------+------------+-----------+-------+
|        Site Type        |  Used | Fixed | Prohibited | Available | Util% |
+-------------------------+-------+-------+------------+-----------+-------+
| Slice LUTs*             | 17680 |     0 |          0 |     20800 | 85.00 |
| Slice Registers         |  8320 |     0 |          0 |     41600 | 20.00 |
| Block RAM Tile          |    12 |     0 |          0 |        50 | 24.00 |
| DSPs                    |    18 |     0 |          0 |        90 | 20.00 |
| Bonded IOB              |    32 |    32 |          0 |       210 | 15.24 |
| BUFGCTRL                |     2 |     0 |          0 |        32 |  6.25 |
+-------------------------+-------+-------+------------+-----------+-------+
"""

SAMPLE_LOG = """\
INFO: [Synth 8-6157] synthesizing module 'top'
WARNING: [Synth 8-327] inferring latch for variable 'next_state_reg'
WARNING: [Synth 8-327] inferring latch for variable 'next_state_reg'
CRITICAL WARNING: [Timing 38-282] The design failed to meet the timing requirements.
ERROR: [Synth 8-6859] multi-driven net on pin led[0]
| NSTD-1 | Error | Unspecified I/O Standard | 2 |
"""


def test_parse_timing_violated() -> None:
    res = parse_timing_summary(SAMPLE_TIMING_VIOLATED, "impl_timing.rpt")
    assert not res.timing_met
    assert res.wns_ns == -0.842
    assert res.tns_ns == -4.120
    assert res.failing_setup_endpoints == 6
    assert res.total_setup_endpoints == 512
    assert res.whs_ns == 0.088
    assert res.wpws_ns == 3.250
    assert len(res.critical_paths) == 1
    cp = res.critical_paths[0]
    assert cp.slack_ns == -0.842
    assert cp.logic_levels == 10
    assert "pipeline" in cp.hint.lower()


def test_parse_utilization_high_lut_warning() -> None:
    res = parse_utilization_report(SAMPLE_UTIL, "impl_util.rpt")
    by_name = {m.resource: m for m in res.metrics}
    assert by_name["LUT"].used == 17680
    assert by_name["LUT"].util_pct == 85.0
    assert by_name["BRAM"].used == 12
    assert by_name["DSP"].used == 18
    assert any("LUT" in w for w in res.warnings)


def test_parse_log_and_drc_dedup_and_hints() -> None:
    res = parse_vivado_log_and_drc([("runme.log", SAMPLE_LOG)])
    assert res.error_count == 3  # 1 Synth error + 2 NSTD-1 DRC errors
    assert res.critical_warning_count == 1
    assert res.warning_count == 2
    assert any(e.code == "Synth 8-6859" and "multi-driven" in e.suggestion.lower() for e in res.errors)
    assert any(w.code == "Synth 8-327" and w.count == 2 and "latch" in w.suggestion.lower() for w in res.top_warnings)


def test_static_lint_clean_demo_and_broken_rtl(tmp_path: Path) -> None:
    demo_rtl = Path(__file__).resolve().parents[1] / "examples" / "led_blink_demo" / "rtl" / "led_blink.sv"
    clean_res = static_lint_hdl([demo_rtl])
    assert clean_res.passed
    assert clean_res.error_count == 0
    assert clean_res.warning_count == 0

    bad_rtl = tmp_path / "bad_module.sv"
    bad_rtl.write_text(
        """\
module bad_module(input logic clk, input logic [1:0] sel, output logic y, output logic q);
    always_ff @(posedge clk) begin
        q = sel[0];
    end
    always_comb begin
        case (sel)
            2'b00: y <= 1'b0;
            2'b01: y <= 1'b1;
        endcase
    end
endmodule
""",
        encoding="utf-8",
    )
    bad_res = static_lint_hdl([bad_rtl])
    rules = {i.rule for i in bad_res.issues}
    assert not bad_res.passed
    assert "RTL-BLOCKING-IN-SEQ" in rules
    assert "RTL-NONBLOCKING-IN-COMB" in rules
    assert "RTL-CASE-NO-DEFAULT" in rules
