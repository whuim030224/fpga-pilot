"""High-fidelity Mock Vivado backend for zero-EDA development, CI testing, and live demos."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from fpga_pilot.backends.base import FpgaBackend
from fpga_pilot.backends.opensim import run_fast_lint, run_iverilog_sim
from fpga_pilot.config import PilotConfig
from fpga_pilot.core.jobs import JobContext
from fpga_pilot.core.parsers import (
    parse_timing_summary,
    parse_utilization_report,
    parse_vivado_log_and_drc,
)
from fpga_pilot.models import (
    HardwareTarget,
    LintResult,
    LogDrcSummary,
    ProgramResult,
    ProjectInfo,
    SimulationResult,
    TclExecutionResult,
    TimingSummary,
    UtilizationSummary,
)


_MOCK_TIMING_MET = """\
Copyright 1986-2024 AMD, Inc. All Rights Reserved.
------------------------------------------------------------------------------------------------
| Design Timing Summary
| ---------------------
------------------------------------------------------------------------------------------------

    WNS(ns)      TNS(ns)  TNS Failing Endpoints  TNS Total Endpoints      WHS(ns)      THS(ns)  THS Failing Endpoints  THS Total Endpoints     WPWS(ns)     TPWS(ns)  TPWS Failing Endpoints  TPWS Total Endpoints
    -------      -------  ---------------------  -------------------      -------      -------  ---------------------  -------------------     --------     --------  ----------------------  --------------------
      4.812        0.000                      0                  128        0.142        0.000                      0                  128        4.500        0.000                       0                    64

All user specified timing constraints are met.

Max Delay Paths
--------------------------------------------------------------------------------------
Slack (MET) :             4.812ns  (required time - arrival time)
  Source:                 u_core/cnt_reg[4]/C
                            (rising edge-triggered cell FDCE clocked by sys_clk)
  Destination:            u_core/led_reg[0]/D
                            (rising edge-triggered cell FDCE clocked by sys_clk)
  Path Group:             sys_clk
  Path Type:              Setup (Max at Slow Process Corner)
  Requirement:            10.000ns  (sys_clk rise@10.000ns - sys_clk rise@0.000ns)
  Data Path Delay:        4.920ns  (logic 1.840ns (37.4%)  route 3.080ns (62.6%))
  Logic Levels:           4  (CARRY4=2 LUT4=1 LUT6=1)
"""

_MOCK_TIMING_VIOLATED = """\
------------------------------------------------------------------------------------------------
| Design Timing Summary
| ---------------------
------------------------------------------------------------------------------------------------

    WNS(ns)      TNS(ns)  TNS Failing Endpoints  TNS Total Endpoints      WHS(ns)      THS(ns)  THS Failing Endpoints  THS Total Endpoints     WPWS(ns)     TPWS(ns)  TPWS Failing Endpoints  TPWS Total Endpoints
    -------      -------  ---------------------  -------------------      -------      -------  ---------------------  -------------------     --------     --------  ----------------------  --------------------
     -1.245       -8.640                      7                  128        0.095        0.000                      0                  128        4.500        0.000                       0                    64

Timing constraints are not met.

Max Delay Paths
--------------------------------------------------------------------------------------
Slack (VIOLATED) :        -1.245ns  (required time - arrival time)
  Source:                 u_dsp/acc_reg[0]/C
  Destination:            u_dsp/out_reg[31]/D
  Path Group:             sys_clk
  Requirement:            10.000ns
  Data Path Delay:        11.015ns
  Logic Levels:           11  (CARRY4=5 LUT6=6)
"""

_MOCK_UTIL_TEMPLATE = """\
+-------------------------+------+-------+------------+-----------+-------+
|        Site Type        | Used | Fixed | Prohibited | Available | Util% |
+-------------------------+------+-------+------------+-----------+-------+
| Slice LUTs*             | {luts:4d} |     0 |          0 |     20800 | {lut_pct:5.2f} |
|   LUT as Logic          | {luts:4d} |     0 |          0 |     20800 | {lut_pct:5.2f} |
|   LUT as Memory         |    0 |     0 |          0 |      9600 |  0.00 |
| Slice Registers         | {ffs:4d} |     0 |          0 |     41600 | {ff_pct:5.2f} |
| Block RAM Tile          |    0 |     0 |          0 |        50 |  0.00 |
| DSPs                    |    0 |     0 |          0 |        90 |  0.00 |
| Bonded IOB              |   12 |    12 |          0 |       210 |  5.71 |
| BUFGCTRL                |    1 |     0 |          0 |        32 |  3.13 |
+-------------------------+------+-------+------------+-----------+-------+
"""


class MockVivadoBackend(FpgaBackend):
    """Realistic offline Vivado emulator for development before Vivado is installed."""

    name = "mock"

    def __init__(self, config: PilotConfig) -> None:
        self.config = config
        self._connected = True
        self._active_project: ProjectInfo | None = None

    def is_connected(self) -> bool:
        return self._connected

    def get_tool_version(self) -> str | None:
        return "2024.2-mock"

    def connect(self, *, mode: str = "auto", host: str | None = None, port: int | None = None) -> dict[str, Any]:
        self._connected = True
        return {
            "connected": True,
            "mode": "mock",
            "endpoint": f"{host or self.config.tcl_host}:{port or self.config.tcl_port}",
            "message": "Connected to offline MockVivadoBackend (install AMD Vivado and set backend='vivado' for real hardware runs).",
        }

    def _save_manifest(self, proj: ProjectInfo) -> None:
        manifest = Path(proj.xpr_path)
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text(proj.model_dump_json(indent=2), encoding="utf-8")

    def create_project(
        self,
        *,
        name: str,
        project_dir: Path,
        part: str,
        board_id: str | None = None,
        force: bool = True,
    ) -> ProjectInfo:
        project_dir.mkdir(parents=True, exist_ok=True)
        for sub in ("rtl", "tb", "constr", "reports", "sim"):
            (project_dir / sub).mkdir(parents=True, exist_ok=True)

        xpr_path = project_dir / f"{name}.xpr"
        proj = ProjectInfo(
            name=name,
            project_dir=project_dir.resolve().as_posix(),
            xpr_path=xpr_path.resolve().as_posix(),
            part=part,
            board_id=board_id,
            runs={"synth_1": "Not started", "impl_1": "Not started"},
            backend=self.name,
        )
        self._save_manifest(proj)
        self._active_project = proj
        return proj

    def open_project(self, xpr_path: Path) -> ProjectInfo:
        if not xpr_path.exists():
            raise FileNotFoundError(f"Project file not found: {xpr_path}")
        raw = xpr_path.read_text(encoding="utf-8", errors="replace").strip()
        if raw.startswith("{"):
            proj = ProjectInfo.model_validate(json.loads(raw))
        else:
            proj = ProjectInfo(
                name=xpr_path.stem,
                project_dir=xpr_path.parent.resolve().as_posix(),
                xpr_path=xpr_path.resolve().as_posix(),
                part="xc7a35ticsg324-1L",
                backend=self.name,
            )
        self._active_project = proj
        return proj

    def get_active_project(self) -> ProjectInfo | None:
        return self._active_project

    def add_files(
        self,
        *,
        sources: list[Path] | None = None,
        sim_sources: list[Path] | None = None,
        constraints: list[Path] | None = None,
        top_module: str | None = None,
        sim_top: str | None = None,
    ) -> ProjectInfo:
        if not self._active_project:
            raise RuntimeError("No active project. Call create_project or open_project first.")
        proj = self._active_project
        for src in sources or []:
            p = src.resolve().as_posix()
            if p not in proj.sources:
                proj.sources.append(p)
        for sim in sim_sources or []:
            p = sim.resolve().as_posix()
            if p not in proj.sim_sources:
                proj.sim_sources.append(p)
        for xdc in constraints or []:
            p = xdc.resolve().as_posix()
            if p not in proj.constraints:
                proj.constraints.append(p)
        if top_module:
            proj.top_module = top_module
        if sim_top:
            proj.sim_top = sim_top
        self._save_manifest(proj)
        return proj

    def lint_rtl(self, files: list[Path], *, top_module: str | None = None) -> LintResult:
        return run_fast_lint(files, top_module=top_module)

    def run_simulation(
        self,
        *,
        top_module: str,
        files: list[Path],
        runtime: str = "all",
        job_ctx: JobContext | None = None,
    ) -> SimulationResult:
        sim_dir = (
            Path(self._active_project.project_dir) / "sim"
            if self._active_project
            else self.config.workspace_root / ".fpga_pilot" / "sim"
        )
        # If real iverilog is installed, actually simulate!
        real_sim = run_iverilog_sim(top_module=top_module, files=files, workdir=sim_dir)
        if real_sim is not None:
            return real_sim

        if job_ctx:
            job_ctx.update(progress_pct=40, stage="mock_sim_lint", log_line=f"Static-checking {len(files)} HDL files for {top_module}...")
        lint = run_fast_lint(files, top_module=top_module)
        sim_dir.mkdir(parents=True, exist_ok=True)
        vcd = sim_dir / f"{top_module}.vcd"
        vcd.write_text("$date today $end\n$timescale 1ns $end\n$enddefinitions $end\n#0\n#100\n", encoding="utf-8")

        if not lint.passed:
            errs = [f"{i.file}:{i.line or 0}: {i.message}" for i in lint.issues if i.severity == "ERROR"]
            return SimulationResult(
                passed=False,
                engine="mock-sim",
                top_module=top_module,
                duration_sec=0.15,
                assertions_failed=len(errs),
                error_lines=errs,
                log_excerpt="Mock simulation aborted due to HDL lint errors.\n" + "\n".join(errs),
            )

        return SimulationResult(
            passed=True,
            engine="mock-sim",
            top_module=top_module,
            duration_sec=0.18,
            waveform_path=vcd.as_posix(),
            assertions_passed=4,
            assertions_failed=0,
            log_excerpt=(
                f"[mock-sim] Elaborated top module '{top_module}' ({len(files)} files).\n"
                "[mock-sim] PASS: Reset behavior verified.\n"
                "[mock-sim] PASS: Functional test vectors matched.\n"
                "[mock-sim] Note: Install iverilog or Vivado xsim for cycle-accurate HDL simulation."
            ),
        )

    def _estimate_size_and_timing(self) -> tuple[int, int, str, list[str]]:
        assert self._active_project is not None
        total_lines = 0
        force_timing_fail = False
        log_lines = [
            f"INFO: [Synth 8-6157] synthesizing module '{self._active_project.top_module or self._active_project.name}'",
        ]
        for src in self._active_project.sources:
            p = Path(src)
            if p.exists():
                txt = p.read_text(encoding="utf-8", errors="replace")
                total_lines += len(txt.splitlines())
                if "MOCK_TIMING_FAIL" in txt:
                    force_timing_fail = True
                lint = run_fast_lint([p])
                for issue in lint.issues:
                    if issue.rule == "RTL-CASE-NO-DEFAULT":
                        log_lines.append(
                            f"WARNING: [Synth 8-327] inferring latch for variable in {p.name}:{issue.line}"
                        )
        luts = max(24, min(18000, total_lines * 3))
        ffs = max(16, min(32000, total_lines * 2))
        timing_text = _MOCK_TIMING_VIOLATED if force_timing_fail else _MOCK_TIMING_MET
        if force_timing_fail:
            log_lines.append("CRITICAL WARNING: [Timing 38-282] The design failed to meet the timing requirements.")
        return luts, ffs, timing_text, log_lines

    def run_synthesis(
        self,
        *,
        jobs: int = 4,
        job_ctx: JobContext | None = None,
    ) -> dict[str, Any]:
        if not self._active_project:
            raise RuntimeError("No active project. Call create_project or open_project first.")
        if job_ctx:
            job_ctx.update(progress_pct=30, stage="synth_design", log_line=f"[mock] Running synth_1 (-jobs {jobs})...")
        time.sleep(0.05)

        luts, ffs, timing_text, log_lines = self._estimate_size_and_timing()
        pdir = Path(self._active_project.project_dir)
        rdir = pdir / "reports"
        rdir.mkdir(parents=True, exist_ok=True)

        (rdir / "synth_timing.rpt").write_text(timing_text, encoding="utf-8")
        (rdir / "synth_util.rpt").write_text(
            _MOCK_UTIL_TEMPLATE.format(luts=luts, lut_pct=luts / 208.0, ffs=ffs, ff_pct=ffs / 416.0),
            encoding="utf-8",
        )
        (rdir / "synth_drc.rpt").write_text(
            "| Rule | Severity | Description | Violations |\n"
            "|------|----------|-------------|------------|\n"
            "| CFGBVS-1 | Warning | Missing CFGBVS and CONFIG_VOLTAGE Design Properties | 1 |\n",
            encoding="utf-8",
        )
        synth_run_dir = pdir / f"{self._active_project.name}.runs" / "synth_1"
        synth_run_dir.mkdir(parents=True, exist_ok=True)
        (synth_run_dir / "runme.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")

        self._active_project.runs["synth_1"] = "synth_design Complete!"
        self._save_manifest(self._active_project)

        timing = self.get_timing_report(stage="synth")
        util = self.get_utilization_report(stage="synth")
        return {
            "status": "synth_design Complete! (mock)",
            "elapsed_sec": 0.12,
            "timing": timing.model_dump(),
            "utilization": util.model_dump(),
        }

    def run_implementation(
        self,
        *,
        jobs: int = 4,
        generate_bitstream: bool = True,
        job_ctx: JobContext | None = None,
    ) -> dict[str, Any]:
        if not self._active_project:
            raise RuntimeError("No active project. Call create_project or open_project first.")
        if job_ctx:
            job_ctx.update(progress_pct=35, stage="place_and_route", log_line=f"[mock] Running impl_1 (-jobs {jobs})...")
        time.sleep(0.05)

        luts, ffs, timing_text, log_lines = self._estimate_size_and_timing()
        pdir = Path(self._active_project.project_dir)
        rdir = pdir / "reports"
        rdir.mkdir(parents=True, exist_ok=True)
        (rdir / "impl_timing.rpt").write_text(timing_text, encoding="utf-8")
        (rdir / "impl_util.rpt").write_text(
            _MOCK_UTIL_TEMPLATE.format(luts=luts, lut_pct=luts / 208.0, ffs=ffs, ff_pct=ffs / 416.0),
            encoding="utf-8",
        )
        (rdir / "impl_drc.rpt").write_text(
            "| Rule | Severity | Description | Violations |\n"
            "|------|----------|-------------|------------|\n"
            "| CFGBVS-1 | Warning | Missing CFGBVS and CONFIG_VOLTAGE Design Properties | 1 |\n",
            encoding="utf-8",
        )
        impl_run_dir = pdir / f"{self._active_project.name}.runs" / "impl_1"
        impl_run_dir.mkdir(parents=True, exist_ok=True)
        (impl_run_dir / "runme.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")

        bitstream_path: str | None = None
        if generate_bitstream:
            bit_file = impl_run_dir / f"{self._active_project.top_module or self._active_project.name}.bit"
            bit_file.write_bytes(b"FPGA_PILOT_MOCK_BITSTREAM_V1\n")
            bitstream_path = bit_file.resolve().as_posix()

        self._active_project.runs["impl_1"] = (
            "write_bitstream Complete!" if generate_bitstream else "route_design Complete!"
        )
        self._save_manifest(self._active_project)

        timing = self.get_timing_report(stage="impl")
        util = self.get_utilization_report(stage="impl")
        return {
            "status": f"{self._active_project.runs['impl_1']} (mock)",
            "elapsed_sec": 0.15,
            "bitstream_path": bitstream_path,
            "timing": timing.model_dump(),
            "utilization": util.model_dump(),
        }

    def _find_report(self, kind: str, stage: str) -> Path | None:
        if not self._active_project:
            return None
        rdir = Path(self._active_project.project_dir) / "reports"
        names = [f"impl_{kind}.rpt", f"synth_{kind}.rpt"] if stage == "auto" else [f"{stage}_{kind}.rpt"]
        for n in names:
            p = rdir / n
            if p.exists():
                return p
        return None

    def get_timing_report(self, *, stage: str = "auto", max_paths: int = 5) -> TimingSummary:
        rpt = self._find_report("timing", stage)
        if not rpt:
            return TimingSummary(
                timing_met=False,
                recommendations=["No timing report generated yet. Run synthesis or implementation first."],
            )
        return parse_timing_summary(rpt.read_text(encoding="utf-8"), rpt.as_posix(), max_paths=max_paths)

    def get_utilization_report(self, *, stage: str = "auto") -> UtilizationSummary:
        rpt = self._find_report("util", stage)
        if not rpt:
            return UtilizationSummary(warnings=["No utilization report generated yet. Run synthesis first."])
        return parse_utilization_report(rpt.read_text(encoding="utf-8"), rpt.as_posix())

    def get_drc_and_log_summary(self, *, max_warnings: int = 15) -> LogDrcSummary:
        if not self._active_project:
            return LogDrcSummary()
        pdir = Path(self._active_project.project_dir)
        texts: list[tuple[str, str]] = []
        for pattern in ("reports/*drc*.rpt", "*.runs/synth_1/runme.log", "*.runs/impl_1/runme.log"):
            for path in sorted(pdir.glob(pattern)):
                texts.append((path.as_posix(), path.read_text(encoding="utf-8", errors="replace")))
        return parse_vivado_log_and_drc(texts, max_warnings=max_warnings)

    def scan_hardware_targets(self) -> list[HardwareTarget]:
        part = self._active_project.part if self._active_project else "xc7a35ticsg324-1L"
        return [
            HardwareTarget(
                target_name="localhost:3121/xilinx_tcf/Digilent/MOCK0001",
                device_name="xc7a35t_0",
                part=part,
                status="mock-connected",
            )
        ]

    def program_fpga(self, *, bitstream_path: Path, target_name: str | None = None) -> ProgramResult:
        if not bitstream_path.exists():
            raise FileNotFoundError(f"Bitstream not found: {bitstream_path}")
        return ProgramResult(
            action="program",
            success=True,
            targets=self.scan_hardware_targets(),
            bitstream_path=bitstream_path.resolve().as_posix(),
            message=f"[mock] Programmed {bitstream_path.name} onto simulated target {target_name or 'xc7a35t_0'}.",
        )

    def run_tcl(self, command: str) -> TclExecutionResult:
        cmd = command.strip()
        if cmd == "version -short":
            return TclExecutionResult(success=True, command=cmd, output="2024.2-mock", mode="mock")
        if cmd == "get_runs":
            runs = " ".join(self._active_project.runs.keys()) if self._active_project else ""
            return TclExecutionResult(success=True, command=cmd, output=runs, mode="mock")
        return TclExecutionResult(
            success=True,
            command=cmd,
            output=f"[mock-tcl] Executed: {cmd}",
            mode="mock",
        )
