"""Unit tests for BoardRegistry and XDC safety guardrails."""

from pathlib import Path

from fpga_pilot.core.boards import BoardRegistry, validate_xdc_text


BOARDS_DIR = Path(__file__).resolve().parents[1] / "configs" / "boards"
DEMO_XDC = Path(__file__).resolve().parents[1] / "examples" / "led_blink_demo" / "constr" / "arty_a7_35t.xdc"


def test_valid_arty_a7_xdc() -> None:
    reg = BoardRegistry(BOARDS_DIR)
    board = reg.get("arty_a7_35t")
    assert board is not None
    res = validate_xdc_text(DEMO_XDC.read_text(encoding="utf-8"), str(DEMO_XDC), board)
    assert res.valid
    assert res.error_count == 0
    assert res.warning_count == 0
    assert "clk" in res.clocks_defined
    assert res.ports_checked == 7


def test_xdc_catches_voltage_hazard_and_duplicate_pin() -> None:
    reg = BoardRegistry(BOARDS_DIR)
    zcu104 = reg.get("zcu104")
    assert zcu104 is not None

    dangerous_xdc = """\
# Assigning LVCMOS33 onto 1.8V HP Bank 68 pin F23!
set_property -dict { PACKAGE_PIN F23 IOSTANDARD LVCMOS33 } [get_ports { clk_p }]
# Duplicate pin D5 assigned twice
set_property PACKAGE_PIN D5 [get_ports { led0 }]
set_property IOSTANDARD LVCMOS33 [get_ports { led0 }]
set_property PACKAGE_PIN D5 [get_ports { led1 }]
"""
    res = validate_xdc_text(dangerous_xdc, "bad.xdc", zcu104)
    assert not res.valid
    codes = {i.code for i in res.issues}
    assert "XDC-VOLTAGE-MISMATCH" in codes
    assert "XDC-DUP-PIN" in codes
    assert "XDC-MISSING-IOSTD" in codes
    assert "XDC-MISSING-CLOCK" in codes
