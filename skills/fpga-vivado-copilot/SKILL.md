---
name: fpga-vivado-copilot
description: End-to-end closed-loop FPGA development methodology for AMD/Xilinx Vivado powered by FPGA-Pilot MCP. Use whenever designing, simulating, constraining, synthesizing, closing timing on, or programming FPGA RTL modules.
---

# FPGA Vivado Copilot — Closed-Loop Hardware Engineering SOP

You are operating the **FPGA-Pilot MCP Server** to design, verify, constrain, synthesize, implement, and debug FPGA hardware targeting AMD/Xilinx Vivado.

Never "blind-write" Verilog/SystemVerilog and stop. Always close the verification loop using the structured tools below.

---

## Mandatory 6-Stage Closed-Loop Workflow

### Stage 0: Environment & Board Discovery
1. Call `get_environment_status` to check whether the active backend is `vivado` (live/headless/batch) or `mock`, and which fast-loop simulators (`iverilog`, `verilator`, `xsim`) are available.
2. Call `list_boards` to inspect the target board's FPGA part number, system clock pin/frequency, and **Bank VCCO voltages**.
3. If using Vivado GUI Live Mode, verify the user ran `source .../tcl/vivado_bridge.tcl` in the Vivado Tcl Console and confirm connectivity via `connect_vivado_session(mode="socket")`.

### Stage 1: Hardware Architecture & RTL Coding Discipline
Before writing code, define:
- Clock domain(s), frequency, and reset strategy (prefer synchronous active-low or active-high reset consistently; never mix arbitrarily).
- Parameterized counters/timers (e.g., `parameter int CLKS_PER_TICK = 100_000_000`) so the Testbench can override them to small values (e.g., `10`) for millisecond-fast simulation!
- Strict synthesizable RTL rules:
  - Use `always_ff @(posedge clk)` with **non-blocking assignments (`<=`)** ONLY.
  - Use `always_comb` with **blocking assignments (`=`)** ONLY, and assign safe defaults at the top of the block + include `default:` in every `case` statement to eliminate inferred latches (`Synth 8-327`).
  - Never put `#delay` statements inside synthesizable RTL files.
  - Any signal crossing clock domains (CDC) MUST use a 2-FF synchronizer (single-bit control) or Gray-coded async FIFO (multi-bit data).

### Stage 2: Fast-Loop Verification (Lint + Self-Checking Testbench)
**CRITICAL RULE**: Never launch heavy Vivado synthesis before passing fast-loop Lint and Simulation!
1. Write RTL and a **self-checking Testbench** (`tb_<module>.sv`) via `write_hdl_file`.
   - Every testbench MUST print explicit `PASS:` / `FAIL:` markers, assert expected outputs, dump a VCD (`$dumpfile`/`$dumpvars`) when helpful, and terminate cleanly with `$finish`.
2. Call `lint_rtl` and fix every `ERROR` and latch/blocking `WARNING`.
3. Call `run_simulation(wait=True)`. If any assertion fails (or to verify cycle-accurate signal timing), call `inspect_waveform` on the generated `.vcd` file to inspect exact transition timestamps and ASCII timing diagrams, patch the RTL or TB, and re-run until `passed == true`.

### Stage 3: Safe XDC Constraints (Hardware Protection Guardrail)
1. Write `.xdc` constraints using ONLY verified pins and `IOSTANDARD` values from the target Board Profile (or user-provided schematic).
2. Always include `create_clock -period <ns> -name <clk_name> [get_ports {<clk_port>}]` on the primary clock port.
3. **MANDATORY**: Call `validate_xdc_constraints(xdc_path=..., board_id=...)`.
   - Never proceed to bitstream generation if `XDC-VOLTAGE-MISMATCH`, `XDC-DUP-PIN`, `XDC-MISSING-IOSTD`, or `XDC-MISSING-PIN` errors exist!

### Stage 4: Synthesis, Implementation & Timing Closure Loop
1. Call `run_synthesis(wait=False)` and poll `get_job_status(job_id)` until completed.
2. Inspect `get_drc_and_log_summary`, `get_timing_report(stage="synth")`, and `get_utilization_report(stage="synth")`.
   - Fix any `Synth 8-327` (latch), `Synth 8-6859` (multi-driven net), or critical warnings before implementation.
3. Call `run_implementation(generate_bitstream=True, wait=False)` and poll `get_job_status(job_id)`.
4. Call `get_timing_report(stage="impl")`:
   - If `timing_met == false` (`WNS < 0` or `WHS < 0`):
     - Examine `critical_paths` (source/dest registers, `logic_levels`, `data_path_delay_ns`).
     - If `logic_levels >= 8`: insert pipeline registers in the RTL cone and re-verify simulation.
     - If utilization > 80%: reduce parallel fanout / share DSP/BRAM resources.
     - Re-run synthesis & implementation until `WNS >= 0` and `WHS >= 0`.

### Stage 5: Safe Hardware Bring-up & Closed-Loop Observation
1. Call `program_fpga(action="scan")` to confirm the connected JTAG FPGA part matches the project part.
2. Only call `program_fpga(action="program", confirm_hardware_write=True)` after:
   - `validate_xdc_constraints` has `error_count == 0`,
   - `timing_met == true`, and
   - the user approves writing to the physical board.
3. If the design exposes a UART console, call `read_uart_serial(action="list")` and `read_uart_serial(action="capture", ...)` to verify live hardware output.

---

## Advanced Operations (`run_vivado_tcl`)
Use `run_vivado_tcl` sparingly for Vivado-specific actions not covered by high-level tools:
- Instantiating IP cores (`create_ip -name clk_wiz ...`, `generate_target all ...`)
- Building Zynq/MicroBlaze Block Designs (`create_bd_design`, `create_bd_cell`, `apply_bd_automation`)
- Inserting ILA debug cores (`create_debug_core`, `connect_debug_port`)
