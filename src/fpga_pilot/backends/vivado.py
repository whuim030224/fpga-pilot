"""Production AMD/Xilinx Vivado backend supporting Tcl Socket, Headless, and Batch modes."""

from __future__ import annotations

import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from fpga_pilot.backends.base import FpgaBackend
from fpga_pilot.backends.opensim import run_fast_lint, run_iverilog_sim, run_xsim_standalone
from fpga_pilot.backends.tcl_client import TclBridgeError, VivadoTclClient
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


_UNSAFE_TCL_PATTERNS = (
    re.compile(r"(^|[;\s\[])exec\s+", re.IGNORECASE),
    re.compile(r"(^|[;\s\[])file\s+delete\b", re.IGNORECASE),
    re.compile(r"(^|[;\s\[])open\s+\|", re.IGNORECASE),
)


def _tcl_path(path: Path) -> str:
    return path.resolve().as_posix()


def _tcl_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("[", "\\[")
    return f'"{escaped}"'


class VivadoBackend(FpgaBackend):
    """AMD/Xilinx Vivado backend powered by persistent Tcl Socket Bridge + Batch fallback."""

    name = "vivado"

    def __init__(self, config: PilotConfig) -> None:
        self.config = config
        self.client = VivadoTclClient(
            host=config.tcl_host,
            port=config.tcl_port,
            timeout_sec=config.tcl_timeout_sec,
        )
        self._active_project: ProjectInfo | None = None
        self._cached_version: str | None = None

    def _vivado_bin_dir(self) -> Path | None:
        exe = self.config.resolved_vivado_exe()
        return Path(exe).parent if exe else None

    def is_connected(self) -> bool:
        return self.client.ping(timeout=1.5)

    def get_tool_version(self) -> str | None:
        if self.is_connected():
            try:
                info = self.client.info(timeout=3.0)
                if info.get("version"):
                    self._cached_version = info["version"]
                    return self._cached_version
            except TclBridgeError:
                pass
        if self._cached_version:
            return self._cached_version
        exe = self.config.resolved_vivado_exe()
        if exe:
            # Fast heuristic from install path (e.g., .../Vivado/2024.2/bin/vivado.bat)
            m = re.search(r"(20\d{2}\.\d)", exe)
            if m:
                self._cached_version = m.group(1)
                return self._cached_version
        return None

    def connect(self, *, mode: str = "auto", host: str | None = None, port: int | None = None) -> dict[str, Any]:
        if host:
            self.client.host = host
        if port:
            self.client.port = port

        if self.client.ping(timeout=1.5):
            info = self.client.info()
            return {
                "connected": True,
                "mode": "socket_existing",
                "endpoint": f"{self.client.host}:{self.client.port}",
                "info": info,
            }

        if mode in ("auto", "headless"):
            exe = self.config.resolved_vivado_exe()
            if not exe:
                raise RuntimeError(
                    "Vivado executable not found on this machine. Install Vivado or set FPGA_PILOT_VIVADO_PATH, "
                    "or start `source vivado_bridge.tcl` inside an existing Vivado GUI session."
                )
            info = self.client.spawn_headless(
                vivado_exe=exe,
                bridge_script=self.config.tcl_bridge_script,
                workdir=self.config.workspace_root / ".fpga_pilot",
            )
            return {
                "connected": True,
                "mode": "headless_spawned",
                "endpoint": f"{self.client.host}:{self.client.port}",
                "info": info,
            }

        if mode == "socket":
            raise RuntimeError(
                f"No Vivado Tcl bridge listening at {self.client.host}:{self.client.port}. "
                f"In Vivado GUI Tcl Console, run: source {_tcl_path(self.config.tcl_bridge_script)}"
            )

        return {
            "connected": False,
            "mode": "batch",
            "endpoint": f"{self.client.host}:{self.client.port}",
            "message": "Using stateless Vivado batch CLI fallback mode.",
        }

    def _exec_tcl(self, script: str, *, timeout: float | None = None, allow_batch_fallback: bool = True) -> TclExecutionResult:
        if self.client.ping(timeout=1.5):
            return self.client.execute(script, timeout=timeout)

        # Auto-spawn headless Vivado when configured
        if self.config.vivado_mode in ("auto", "headless") and self.config.resolved_vivado_exe():
            try:
                self.connect(mode="headless")
                return self.client.execute(script, timeout=timeout)
            except Exception:
                if not allow_batch_fallback:
                    raise

        if not allow_batch_fallback:
            return TclExecutionResult(
                success=False,
                command=script,
                error=f"Vivado Tcl bridge not reachable at {self.client.host}:{self.client.port}.",
                mode="socket",
            )

        exe = self.config.resolved_vivado_exe()
        if not exe:
            return TclExecutionResult(
                success=False,
                command=script,
                error="Vivado executable not installed and no Tcl bridge is connected.",
                mode="batch",
            )

        start = time.monotonic()
        with tempfile.NamedTemporaryFile("w", suffix=".tcl", delete=False, encoding="utf-8") as tmp:
            full_script = script
            if self._active_project and Path(self._active_project.xpr_path).exists():
                full_script = f"open_project {_tcl_quote(self._active_project.xpr_path)}\n" + script
            tmp.write(full_script + "\n")
            tmp_path = Path(tmp.name)

        try:
            proc = subprocess.run(
                [exe, "-mode", "batch", "-nojournal", "-nolog", "-source", str(tmp_path)],
                capture_output=True,
                text=True,
                timeout=timeout or self.config.tcl_timeout_sec,
            )
            combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
            return TclExecutionResult(
                success=proc.returncode == 0,
                command=script,
                output=combined[-4000:],
                error=None if proc.returncode == 0 else combined[-2000:],
                elapsed_sec=round(time.monotonic() - start, 3),
                mode="batch",
            )
        finally:
            tmp_path.unlink(missing_ok=True)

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

        force_flag = "-force" if force else ""
        script = (
            "catch {close_project}\n"
            f"create_project {_tcl_quote(name)} {_tcl_quote(_tcl_path(project_dir))} -part {_tcl_quote(part)} {force_flag}\n"
            "set_property target_language Verilog [current_project]\n"
            "get_property DIRECTORY [current_project]"
        )
        res = self._exec_tcl(script)
        if not res.success:
            raise RuntimeError(f"Vivado create_project failed: {res.error}")

        xpr_path = project_dir / f"{name}.xpr"
        info = ProjectInfo(
            name=name,
            project_dir=_tcl_path(project_dir),
            xpr_path=_tcl_path(xpr_path),
            part=part,
            board_id=board_id,
            runs={"synth_1": "Not started", "impl_1": "Not started"},
            backend=self.name,
        )
        self._active_project = info
        return info

    def open_project(self, xpr_path: Path) -> ProjectInfo:
        script = (
            "catch {close_project}\n"
            f"open_project {_tcl_quote(_tcl_path(xpr_path))}\n"
            'set p_name [get_property NAME [current_project]]\n'
            'set p_part [get_property PART [current_project]]\n'
            'set p_top [get_property TOP [get_filesets sources_1]]\n'
            'set p_sim [get_property TOP [get_filesets sim_1]]\n'
            'set s_files [get_files -quiet -of_objects [get_filesets sources_1]]\n'
            'set c_files [get_files -quiet -of_objects [get_filesets constrs_1]]\n'
            'set synth_st "Unknown"; catch {set synth_st [get_property STATUS [get_runs synth_1]]}\n'
            'set impl_st "Unknown"; catch {set impl_st [get_property STATUS [get_runs impl_1]]}\n'
            'return "NAME=$p_name\\nPART=$p_part\\nTOP=$p_top\\nSIM=$p_sim\\nSYNTH=$synth_st\\nIMPL=$impl_st\\nSRCS=$s_files\\nCONSTRS=$c_files"'
        )
        res = self._exec_tcl(script)
        if not res.success:
            raise RuntimeError(f"Vivado open_project failed: {res.error}")

        kv: dict[str, str] = {}
        for line in res.output.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                kv[k.strip()] = v.strip()

        info = ProjectInfo(
            name=kv.get("NAME") or xpr_path.stem,
            project_dir=_tcl_path(xpr_path.parent),
            xpr_path=_tcl_path(xpr_path),
            part=kv.get("PART") or "unknown",
            top_module=kv.get("TOP") or None,
            sim_top=kv.get("SIM") or None,
            sources=kv.get("SRCS", "").split() if kv.get("SRCS") else [],
            constraints=kv.get("CONSTRS", "").split() if kv.get("CONSTRS") else [],
            runs={
                "synth_1": kv.get("SYNTH", "Unknown"),
                "impl_1": kv.get("IMPL", "Unknown"),
            },
            backend=self.name,
        )
        self._active_project = info
        return info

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

        lines: list[str] = []
        if sources:
            joined = " ".join(_tcl_quote(_tcl_path(p)) for p in sources)
            lines.append(f"add_files -norecurse -fileset sources_1 [list {joined}]")
        if sim_sources:
            joined = " ".join(_tcl_quote(_tcl_path(p)) for p in sim_sources)
            lines.append(f"add_files -norecurse -fileset sim_1 [list {joined}]")
        if constraints:
            joined = " ".join(_tcl_quote(_tcl_path(p)) for p in constraints)
            lines.append(f"add_files -norecurse -fileset constrs_1 [list {joined}]")
        if top_module:
            lines.append(f"set_property top {_tcl_quote(top_module)} [get_filesets sources_1]")
        if sim_top:
            lines.append(f"set_property top {_tcl_quote(sim_top)} [get_filesets sim_1]")
        lines.append("update_compile_order -fileset sources_1")
        lines.append("update_compile_order -fileset sim_1")

        res = self._exec_tcl("\n".join(lines))
        if not res.success:
            raise RuntimeError(f"Vivado add_files failed: {res.error}")

        proj = self._active_project
        if sources:
            for p in sources:
                sp = _tcl_path(p)
                if sp not in proj.sources:
                    proj.sources.append(sp)
        if sim_sources:
            for p in sim_sources:
                sp = _tcl_path(p)
                if sp not in proj.sim_sources:
                    proj.sim_sources.append(sp)
        if constraints:
            for p in constraints:
                sp = _tcl_path(p)
                if sp not in proj.constraints:
                    proj.constraints.append(sp)
        if top_module:
            proj.top_module = top_module
        if sim_top:
            proj.sim_top = sim_top
        return proj

    def lint_rtl(self, files: list[Path], *, top_module: str | None = None) -> LintResult:
        return run_fast_lint(files, top_module=top_module, vivado_bin_dir=self._vivado_bin_dir())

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
        if job_ctx:
            job_ctx.update(progress_pct=20, stage="compiling_sim", log_line=f"Running fast simulation for {top_module}...")

        # Prefer fast standalone xsim or iverilog before Vivado project simulation
        res = run_iverilog_sim(top_module=top_module, files=files, workdir=sim_dir)
        if res is not None:
            return res

        res = run_xsim_standalone(
            top_module=top_module,
            files=files,
            workdir=sim_dir,
            vivado_bin_dir=self._vivado_bin_dir(),
        )
        if res is not None:
            return res

        # Fallback: project-level launch_simulation via Tcl bridge
        if job_ctx:
            job_ctx.update(progress_pct=50, stage="vivado_launch_sim", log_line="Launching Vivado launch_simulation...")
        script = (
            f"set_property top {_tcl_quote(top_module)} [get_filesets sim_1]\n"
            "launch_simulation\n"
            f"run {runtime}\n"
            "close_sim -force"
        )
        tcl_res = self._exec_tcl(script, timeout=300.0)
        return SimulationResult(
            passed=tcl_res.success,
            engine="vivado-tcl-sim",
            top_module=top_module,
            duration_sec=tcl_res.elapsed_sec,
            error_lines=[tcl_res.error] if tcl_res.error else [],
            log_excerpt=tcl_res.output[-2500:],
        )

    def run_synthesis(
        self,
        *,
        jobs: int = 4,
        job_ctx: JobContext | None = None,
    ) -> dict[str, Any]:
        if not self._active_project:
            raise RuntimeError("No active project. Call create_project or open_project first.")

        reports_dir = Path(self._active_project.project_dir) / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        timing_rpt = _tcl_path(reports_dir / "synth_timing.rpt")
        util_rpt = _tcl_path(reports_dir / "synth_util.rpt")
        drc_rpt = _tcl_path(reports_dir / "synth_drc.rpt")

        if job_ctx:
            job_ctx.update(progress_pct=15, stage="launching_synth_1", log_line=f"Launching synth_1 with {jobs} jobs...")

        script = (
            "reset_run synth_1\n"
            f"launch_runs synth_1 -jobs {int(jobs)}\n"
            "wait_on_run synth_1\n"
            'set st [get_property STATUS [get_runs synth_1]]\n'
            'if {[string match "*ERROR*" $st]} { error "synth_1 failed: $st" }\n'
            "open_run synth_1 -name synth_1\n"
            f"report_timing_summary -delay_type min_max -report_unconstrained -max_paths 10 -file {_tcl_quote(timing_rpt)}\n"
            f"report_utilization -file {_tcl_quote(util_rpt)}\n"
            f"report_drc -file {_tcl_quote(drc_rpt)}\n"
            "return $st"
        )
        res = self._exec_tcl(script, timeout=1800.0)
        if not res.success:
            self._active_project.runs["synth_1"] = "Failed"
            raise RuntimeError(f"Synthesis failed: {res.error}")

        self._active_project.runs["synth_1"] = res.output.strip() or "synth_design Complete!"
        if job_ctx:
            job_ctx.update(progress_pct=90, stage="parsing_reports", log_line="Synthesis completed; parsing reports...")

        timing = self.get_timing_report(stage="synth")
        util = self.get_utilization_report(stage="synth")
        return {
            "status": self._active_project.runs["synth_1"],
            "elapsed_sec": res.elapsed_sec,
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

        reports_dir = Path(self._active_project.project_dir) / "reports"
        reports_dir.mkdir(parents=True, exist_ok=True)
        timing_rpt = _tcl_path(reports_dir / "impl_timing.rpt")
        util_rpt = _tcl_path(reports_dir / "impl_util.rpt")
        drc_rpt = _tcl_path(reports_dir / "impl_drc.rpt")

        step_arg = "-to_step write_bitstream" if generate_bitstream else ""
        if job_ctx:
            job_ctx.update(
                progress_pct=15,
                stage="launching_impl_1",
                log_line=f"Launching impl_1 ({'with bitstream' if generate_bitstream else 'route only'})...",
            )

        script = (
            "reset_run impl_1\n"
            f"launch_runs impl_1 {step_arg} -jobs {int(jobs)}\n"
            "wait_on_run impl_1\n"
            'set st [get_property STATUS [get_runs impl_1]]\n'
            'if {[string match "*ERROR*" $st]} { error "impl_1 failed: $st" }\n'
            "open_run impl_1\n"
            f"report_timing_summary -delay_type min_max -report_unconstrained -max_paths 10 -file {_tcl_quote(timing_rpt)}\n"
            f"report_utilization -file {_tcl_quote(util_rpt)}\n"
            f"report_drc -file {_tcl_quote(drc_rpt)}\n"
            "return $st"
        )
        res = self._exec_tcl(script, timeout=3600.0)
        if not res.success:
            self._active_project.runs["impl_1"] = "Failed"
            raise RuntimeError(f"Implementation failed: {res.error}")

        self._active_project.runs["impl_1"] = res.output.strip() or "route_design Complete!"
        bit_candidates = list(Path(self._active_project.project_dir).rglob("*.bit"))
        bitstream_path = _tcl_path(bit_candidates[0]) if bit_candidates else None

        timing = self.get_timing_report(stage="impl")
        util = self.get_utilization_report(stage="impl")
        return {
            "status": self._active_project.runs["impl_1"],
            "elapsed_sec": res.elapsed_sec,
            "bitstream_path": bitstream_path,
            "timing": timing.model_dump(),
            "utilization": util.model_dump(),
        }

    def _find_report_file(self, kind: str, stage: str) -> Path | None:
        if not self._active_project:
            return None
        rdir = Path(self._active_project.project_dir) / "reports"
        order = (
            [f"impl_{kind}.rpt", f"synth_{kind}.rpt"]
            if stage == "auto"
            else [f"{stage}_{kind}.rpt"]
        )
        for fname in order:
            cand = rdir / fname
            if cand.exists():
                return cand
        return None

    def get_timing_report(self, *, stage: str = "auto", max_paths: int = 5) -> TimingSummary:
        rpt = self._find_report_file("timing", stage)
        if rpt and rpt.exists():
            return parse_timing_summary(rpt.read_text(encoding="utf-8", errors="replace"), _tcl_path(rpt), max_paths=max_paths)
        res = self._exec_tcl("report_timing_summary -delay_type min_max -max_paths 10 -return_string")
        if not res.success:
            raise RuntimeError(f"Could not generate timing report: {res.error}")
        return parse_timing_summary(res.output, None, max_paths=max_paths)

    def get_utilization_report(self, *, stage: str = "auto") -> UtilizationSummary:
        rpt = self._find_report_file("util", stage)
        if rpt and rpt.exists():
            return parse_utilization_report(rpt.read_text(encoding="utf-8", errors="replace"), _tcl_path(rpt))
        res = self._exec_tcl("report_utilization -return_string")
        if not res.success:
            raise RuntimeError(f"Could not generate utilization report: {res.error}")
        return parse_utilization_report(res.output, None)

    def get_drc_and_log_summary(self, *, max_warnings: int = 15) -> LogDrcSummary:
        if not self._active_project:
            return LogDrcSummary()
        pdir = Path(self._active_project.project_dir)
        texts: list[tuple[str, str]] = []
        for pattern in ("reports/*drc*.rpt", "*.runs/synth_1/runme.log", "*.runs/impl_1/runme.log"):
            for path in sorted(pdir.glob(pattern)):
                texts.append((_tcl_path(path), path.read_text(encoding="utf-8", errors="replace")))
        return parse_vivado_log_and_drc(texts, max_warnings=max_warnings)

    def scan_hardware_targets(self) -> list[HardwareTarget]:
        script = (
            "open_hw_manager\n"
            "catch {connect_hw_server -allow_non_jtag}\n"
            "set out {}\n"
            "foreach tgt [get_hw_targets] {\n"
            "    catch {\n"
            "        current_hw_target $tgt\n"
            "        open_hw_target\n"
            "        foreach dev [get_hw_devices] {\n"
            "            set part [get_property PART $dev]\n"
            '            lappend out "$tgt|$dev|$part"\n'
            "        }\n"
            "        close_hw_target\n"
            "    }\n"
            "}\n"
            'return [join $out "\\n"]'
        )
        res = self._exec_tcl(script, timeout=60.0)
        if not res.success:
            raise RuntimeError(f"Failed to scan JTAG targets: {res.error}")
        targets: list[HardwareTarget] = []
        for line in res.output.splitlines():
            parts = line.strip().split("|")
            if len(parts) == 3:
                targets.append(HardwareTarget(target_name=parts[0], device_name=parts[1], part=parts[2]))
        return targets

    def program_fpga(self, *, bitstream_path: Path, target_name: str | None = None) -> ProgramResult:
        if not bitstream_path.exists():
            raise FileNotFoundError(f"Bitstream file not found: {bitstream_path}")
        tgt_select = f"current_hw_target [get_hw_targets {_tcl_quote(target_name)}]" if target_name else "current_hw_target [lindex [get_hw_targets] 0]"
        script = (
            "open_hw_manager\n"
            "catch {connect_hw_server -allow_non_jtag}\n"
            f"{tgt_select}\n"
            "open_hw_target\n"
            "set dev [lindex [get_hw_devices] 0]\n"
            "current_hw_device $dev\n"
            f"set_property PROGRAM.FILE {_tcl_quote(_tcl_path(bitstream_path))} $dev\n"
            "program_hw_devices $dev\n"
            "refresh_hw_device $dev\n"
            'return "Programmed $dev successfully"'
        )
        res = self._exec_tcl(script, timeout=120.0)
        return ProgramResult(
            action="program",
            success=res.success,
            bitstream_path=_tcl_path(bitstream_path),
            message=res.output if res.success else (res.error or "Program failed"),
        )

    def run_tcl(self, command: str) -> TclExecutionResult:
        if not self.config.allow_unsafe_tcl:
            for pat in _UNSAFE_TCL_PATTERNS:
                if pat.search(command):
                    return TclExecutionResult(
                        success=False,
                        command=command,
                        error=(
                            "Blocked potentially unsafe Tcl command (`exec` / `file delete` / shell pipe). "
                            "Set FPGA_PILOT_ALLOW_UNSAFE_TCL=1 to override."
                        ),
                        mode="blocked",
                    )
        return self._exec_tcl(command)
