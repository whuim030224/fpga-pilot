"""Unit tests for IEEE 1364 VCD waveform parser and ASCII diagram renderer."""

from pathlib import Path

from fpga_pilot.core.vcd_parser import inspect_vcd_file


SAMPLE_VCD = """\
$date today $end
$version Vivado xsim test $end
$timescale 1ns $end
$scope module tb_demo $end
$var wire 1 ! clk $end
$var reg 1 " rst_n $end
$var wire 2 # led [1:0] $end
$var wire 8 $ cnt [7:0] $end
$upscope $end
$enddefinitions $end
#0
$dumpvars
0!
0"
b01 #
b00000000 $
$end
#10
1!
#20
0!
1"
#30
1!
b00000001 $
#40
0!
#50
1!
b10 #
b00000010 $
#60
0!
#70
1!
b01 #
b00000011 $
#80
0!
"""


def test_vcd_parser_transitions_and_ascii(tmp_path: Path) -> None:
    vcd = tmp_path / "sample.vcd"
    vcd.write_text(SAMPLE_VCD, encoding="utf-8")

    res = inspect_vcd_file(vcd, signals=["clk", "rst_n", "led", "cnt"], ascii_width=40)
    assert res.timescale == "1ns"
    assert res.total_duration == 80
    assert res.total_signals_in_file == 4
    by_short = {s.short_name.split("[")[0]: s for s in res.signals}
    assert by_short["rst_n"].initial_value == "0"
    assert by_short["rst_n"].final_value == "1"
    assert by_short["led"].initial_value == "01"
    assert [(t.time, t.value) for t in by_short["led"].transitions] == [
        (0, "01"),
        (50, "10"),
        (70, "01"),
    ]
    assert by_short["cnt"].final_value == "0x03"
    assert "Time" in res.ascii_diagram
    assert "▔" in res.ascii_diagram and "▁" in res.ascii_diagram
    assert "10" in res.ascii_diagram


def test_vcd_parser_time_window(tmp_path: Path) -> None:
    vcd = tmp_path / "window.vcd"
    vcd.write_text(SAMPLE_VCD, encoding="utf-8")

    res = inspect_vcd_file(vcd, signals=["led"], start_time=45, end_time=65, render_ascii=False)
    assert res.window_start == 45
    assert res.window_end == 65
    sig = res.signals[0]
    assert sig.initial_value == "01"
    assert sig.final_value == "10"
    assert [(t.time, t.value) for t in sig.transitions] == [(50, "10")]
