"""Platform-neutral service orchestrator shared by MCP Server and Web Platform API."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fpga_pilot import __version__
from fpga_pilot.backends.base import FpgaBackend
from fpga_pilot.backends.mock_vivado import MockVivadoBackend
from fpga_pilot.backends.vivado import VivadoBackend
from fpga_pilot.config import PilotConfig, discover_fast_sim_tools
from fpga_pilot.core.boards import BoardRegistry, validate_xdc_text
from fpga_pilot.core.jobs import JobContext, JobManager
from fpga_pilot.core.sandbox import WorkspaceSandbox
from fpga_pilot.core.serial_monitor import capture_uart_serial, list_serial_ports
from fpga_pilot.core.vcd_parser import inspect_vcd_file
from fpga_pilot.models import (
    BoardProfile,
    EnvironmentStatus,
    JobRecord,
    LintResult,
    LogDrcSummary,
    ProgramResult,
    ProjectInfo,
    SimulationResult,
    TclExecutionResult,
    TimingSummary,
    UtilizationSummary,
    WaveformInspectionResult,
    XdcValidationResult,
)


class FpgaPilotService:
    """Unified controller for all FPGA development workflows."""

    def __init__(self, config: PilotConfig | None = None) -> None:
        self.config = config or PilotConfig()
        self.sandbox = WorkspaceSandbox(self.config.workspace_root)
        self.boards = BoardRegistry(self.config.boards_dir)
        self.jobs = JobManager(max_workers=2)
        self.backend: FpgaBackend = self._select_backend()

    def _select_backend(self) -> FpgaBackend:
        if self.config.backend == "mock":
            return MockVivadoBackend(self.config)
        if self.config.backend == "vivado":
            return VivadoBackend(self.config)

        # Auto mode: prefer Vivado if executable is found OR a live Tcl bridge is already listening
        vivado = VivadoBackend(self.config)
        if self.config.resolved_vivado_exe() or vivado.is_connected():
            return vivado
        return MockVivadoBackend(self.config)

    def get_environment_status(self) -> EnvironmentStatus:
        vivado_exe = self.config.resolved_vivado_exe()
        notes: list[str] = []
        if self.backend.name == "mock":
            notes.append(
                "Running in offline MockVivadoBackend mode. Install AMD/Xilinx Vivado (recommended on a drive with >60GB free) "
                "or attach to an active Vivado GUI bridge via connect_vivado_session."
            )
        if vivado_exe and not self.backend.is_connected():
            notes.append(
                "Vivado installation detected. Run connect_vivado_session(mode='headless') or source tcl/vivado_bridge.tcl in Vivado GUI for zero-cold-start control."
            )

        active_proj = self.backend.get_active_project()
        return EnvironmentStatus(
            version=__version__,
            active_backend=self.backend.name,
            configured_backend=self.config.backend,
            workspace_root=self.config.workspace_root.as_posix(),
            vivado_executable=vivado_exe,
            vivado_version=self.backend.get_tool_version(),
            vivado_bridge_connected=self.backend.is_connected(),
            tcl_endpoint=f"{self.config.tcl_host}:{self.config.tcl_port}",
            fast_sim_tools=discover_fast_sim_tools(vivado_exe),
            boards_loaded=len(self.boards.list_boards()),
            active_project=active_proj.xpr_path if active_proj else None,
            notes=notes,
        )

    def connect_vivado_session(
        self,
        *,
        mode: str = "auto",
        host: str | None = None,
        port: int | None = None,
    ) -> dict[str, Any]:
        if mode in ("socket", "headless", "batch") and not isinstance(self.backend, VivadoBackend):
            self.backend = VivadoBackend(self.config)
        elif mode == "mock":
            self.backend = MockVivadoBackend(self.config)
        elif mode == "auto" and not isinstance(self.backend, VivadoBackend):
            candidate = VivadoBackend(self.config)
            if host:
                candidate.client.host = host
            if port:
                candidate.client.port = port
            if candidate.is_connected() or self.config.resolved_vivado_exe():
                self.backend = candidate
        return self.backend.connect(mode=mode, host=host, port=port)

    def list_boards(self) -> list[BoardProfile]:
        return self.boards.list_boards()

    def get_board(self, board_id: str) -> BoardProfile | None:
        return self.boards.get(board_id)

    def create_project(
        self,
        *,
        name: str,
        directory: str | None = None,
        part: str | None = None,
        board_id: str | None = None,
        force: bool = True,
    ) -> ProjectInfo:
        resolved_part = part
        resolved_board = board_id
        if board_id:
            board = self.boards.get(board_id)
            if not board:
                available = ", ".join(b.board_id for b in self.boards.list_boards())
                raise ValueError(f"Unknown board_id '{board_id}'. Available boards: {available}")
            resolved_part = resolved_part or board.part
        elif resolved_part:
            matched = self.boards.find_by_part(resolved_part)
            if matched:
                resolved_board = matched.board_id
        else:
            resolved_part = "xc7a35ticsg324-1L"
            resolved_board = "arty_a7_35t"

        target_dir = self.sandbox.resolve(directory or f"projects/{name}")
        return self.backend.create_project(
            name=name,
            project_dir=target_dir,
            part=resolved_part,
            board_id=resolved_board,
            force=force,
        )

    def open_project(self, xpr_path: str) -> ProjectInfo:
        resolved = self.sandbox.resolve(xpr_path, must_exist=True)
        info = self.backend.open_project(resolved)
        if not info.board_id:
            matched = self.boards.find_by_part(info.part)
            if matched:
                info.board_id = matched.board_id
        return info

    def get_active_project(self) -> ProjectInfo | None:
        return self.backend.get_active_project()

    def write_hdl_file(
        self,
        *,
        relative_path: str,
        content: str,
        fileset: str = "auto",
        add_to_project: bool = True,
        set_as_top: bool = False,
        top_module: str | None = None,
    ) -> dict[str, Any]:
        target = self.sandbox.resolve(relative_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

        ext = target.suffix.lower()
        inferred = fileset
        if inferred == "auto":
            if ext == ".xdc":
                inferred = "constrs_1"
            elif target.name.lower().startswith("tb_") or "_tb" in target.stem.lower() or "tb" in target.parts:
                inferred = "sim_1"
            else:
                inferred = "sources_1"

        proj = self.backend.get_active_project()
        registered = False
        if add_to_project and proj is not None:
            kwargs: dict[str, Any] = {}
            if inferred == "sources_1":
                kwargs["sources"] = [target]
                if set_as_top:
                    kwargs["top_module"] = top_module or target.stem
            elif inferred == "sim_1":
                kwargs["sim_sources"] = [target]
                if set_as_top:
                    kwargs["sim_top"] = top_module or target.stem
            elif inferred == "constrs_1":
                kwargs["constraints"] = [target]
            if kwargs:
                proj = self.backend.add_files(**kwargs)
                registered = True

        return {
            "path": target.as_posix(),
            "relative_path": self.sandbox.relpath(target),
            "bytes_written": len(content.encode("utf-8")),
            "lines": len(content.splitlines()),
            "fileset": inferred,
            "registered_in_project": registered,
            "project": proj.model_dump() if proj else None,
        }

    def read_project_file(
        self,
        *,
        path: str,
        start_line: int = 1,
        end_line: int | None = None,
    ) -> dict[str, Any]:
        resolved = self.sandbox.resolve(path, must_exist=True)
        all_lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
        s = max(1, start_line)
        e = min(len(all_lines), end_line) if end_line else min(len(all_lines), s + 399)
        sliced = all_lines[s - 1 : e]
        return {
            "path": resolved.as_posix(),
            "relative_path": self.sandbox.relpath(resolved),
            "total_lines": len(all_lines),
            "start_line": s,
            "end_line": e,
            "content": "\n".join(sliced),
        }

    def add_project_files(
        self,
        *,
        sources: list[str] | None = None,
        sim_sources: list[str] | None = None,
        constraints: list[str] | None = None,
        top_module: str | None = None,
        sim_top: str | None = None,
    ) -> ProjectInfo:
        src_paths = [self.sandbox.resolve(p, must_exist=True) for p in (sources or [])]
        sim_paths = [self.sandbox.resolve(p, must_exist=True) for p in (sim_sources or [])]
        xdc_paths = [self.sandbox.resolve(p, must_exist=True) for p in (constraints or [])]
        return self.backend.add_files(
            sources=src_paths or None,
            sim_sources=sim_paths or None,
            constraints=xdc_paths or None,
            top_module=top_module,
            sim_top=sim_top,
        )

    def lint_rtl(
        self,
        *,
        files: list[str] | None = None,
        top_module: str | None = None,
    ) -> LintResult:
        if files:
            resolved = [self.sandbox.resolve(p, must_exist=True) for p in files]
        else:
            proj = self.backend.get_active_project()
            if not proj or not proj.sources:
                raise ValueError("No files provided and no RTL sources registered in the active project.")
            resolved = [Path(p) for p in proj.sources]
            top_module = top_module or proj.top_module
        return self.backend.lint_rtl(resolved, top_module=top_module)

    def validate_xdc(
        self,
        *,
        xdc_path: str | None = None,
        board_id: str | None = None,
    ) -> XdcValidationResult:
        proj = self.backend.get_active_project()
        if xdc_path:
            resolved = self.sandbox.resolve(xdc_path, must_exist=True)
        elif proj and proj.constraints:
            resolved = Path(proj.constraints[0])
        else:
            raise ValueError("Provide xdc_path or add an XDC constraint file to the active project.")

        effective_board_id = board_id or (proj.board_id if proj else None)
        board = self.boards.get(effective_board_id) if effective_board_id else None
        if not board and proj:
            board = self.boards.find_by_part(proj.part)

        text = resolved.read_text(encoding="utf-8", errors="replace")
        return validate_xdc_text(text, resolved.as_posix(), board)

    def run_simulation(
        self,
        *,
        top_module: str | None = None,
        files: list[str] | None = None,
        runtime: str = "all",
        wait: bool = True,
    ) -> JobRecord:
        proj = self.backend.get_active_project()
        resolved_files: list[Path]
        if files:
            resolved_files = [self.sandbox.resolve(p, must_exist=True) for p in files]
        elif proj:
            resolved_files = [Path(p) for p in (proj.sources + proj.sim_sources)]
        else:
            raise ValueError("Provide files list or open/create an active project first.")

        sim_top = top_module or (proj.sim_top if proj else None)
        if not sim_top:
            # Guess from testbench filename
            tb_candidates = [p.stem for p in resolved_files if p.stem.lower().startswith("tb_") or p.stem.lower().endswith("_tb")]
            sim_top = tb_candidates[0] if tb_candidates else resolved_files[-1].stem

        def _task(ctx: JobContext) -> dict[str, Any]:
            res: SimulationResult = self.backend.run_simulation(
                top_module=sim_top,
                files=resolved_files,
                runtime=runtime,
                job_ctx=ctx,
            )
            return res.model_dump()

        return self.jobs.submit(
            "simulation",
            _task,
            project_name=proj.name if proj else None,
            wait=wait,
        )

    def run_synthesis(self, *, jobs: int | None = None, wait: bool = False) -> JobRecord:
        proj = self.backend.get_active_project()
        if not proj:
            raise RuntimeError("No active project. Call create_project or open_project first.")
        num_jobs = jobs or self.config.default_jobs

        def _task(ctx: JobContext) -> dict[str, Any]:
            return self.backend.run_synthesis(jobs=num_jobs, job_ctx=ctx)

        return self.jobs.submit("synthesis", _task, project_name=proj.name, wait=wait)

    def run_implementation(
        self,
        *,
        jobs: int | None = None,
        generate_bitstream: bool = True,
        wait: bool = False,
    ) -> JobRecord:
        proj = self.backend.get_active_project()
        if not proj:
            raise RuntimeError("No active project. Call create_project or open_project first.")
        num_jobs = jobs or self.config.default_jobs

        def _task(ctx: JobContext) -> dict[str, Any]:
            return self.backend.run_implementation(
                jobs=num_jobs,
                generate_bitstream=generate_bitstream,
                job_ctx=ctx,
            )

        return self.jobs.submit("implementation", _task, project_name=proj.name, wait=wait)

    def get_job_status(self, job_id: str) -> JobRecord:
        rec = self.jobs.get(job_id)
        if not rec:
            raise KeyError(f"Unknown job_id: {job_id}")
        return rec

    def list_jobs(self, limit: int = 20) -> list[JobRecord]:
        return self.jobs.list_jobs(limit=limit)

    def get_timing_report(self, *, stage: str = "auto", max_paths: int = 5) -> TimingSummary:
        return self.backend.get_timing_report(stage=stage, max_paths=max_paths)

    def get_utilization_report(self, *, stage: str = "auto") -> UtilizationSummary:
        return self.backend.get_utilization_report(stage=stage)

    def get_drc_and_log_summary(self, *, max_warnings: int = 15) -> LogDrcSummary:
        return self.backend.get_drc_and_log_summary(max_warnings=max_warnings)

    def program_fpga(
        self,
        *,
        action: str = "scan",
        bitstream_path: str | None = None,
        target_name: str | None = None,
        confirm_hardware_write: bool = False,
    ) -> ProgramResult:
        if action == "scan":
            targets = self.backend.scan_hardware_targets()
            return ProgramResult(
                action="scan",
                success=True,
                targets=targets,
                message=f"Found {len(targets)} JTAG device(s).",
            )

        if not confirm_hardware_write:
            return ProgramResult(
                action="program",
                success=False,
                bitstream_path=bitstream_path,
                message=(
                    "SAFETY GUARDRAIL: Programming physical FPGA hardware requires `confirm_hardware_write=True` "
                    "after verifying XDC pin/voltage constraints and confirming the target board."
                ),
            )

        if bitstream_path:
            resolved_bit = self.sandbox.resolve(bitstream_path, must_exist=True)
        else:
            proj = self.backend.get_active_project()
            if not proj:
                raise ValueError("Provide bitstream_path or open an active project with a generated .bit file.")
            bits = list(Path(proj.project_dir).rglob("*.bit"))
            if not bits:
                raise FileNotFoundError("No .bit file found in active project. Run implementation with generate_bitstream=True first.")
            resolved_bit = bits[0]

        return self.backend.program_fpga(bitstream_path=resolved_bit, target_name=target_name)

    def read_uart_serial(
        self,
        *,
        action: str = "list",
        port: str | None = None,
        baudrate: int = 115200,
        duration_sec: float = 2.0,
        send_text: str | None = None,
    ) -> dict[str, Any]:
        if action == "list":
            return {"ports": list_serial_ports()}
        if not port:
            raise ValueError("Provide `port` (e.g., 'COM3' or '/dev/ttyUSB1') when action='capture'.")
        return capture_uart_serial(
            port,
            baudrate=baudrate,
            duration_sec=duration_sec,
            send_text=send_text,
        )

    def run_vivado_tcl(self, command: str) -> TclExecutionResult:
        return self.backend.run_tcl(command)

    def inspect_waveform(
        self,
        *,
        vcd_path: str | None = None,
        signals: list[str] | None = None,
        start_time: int | None = None,
        end_time: int | None = None,
        max_transitions: int = 40,
        render_ascii: bool = True,
        ascii_width: int = 64,
    ) -> WaveformInspectionResult:
        if vcd_path:
            resolved = self.sandbox.resolve(vcd_path, must_exist=True)
        else:
            proj = self.backend.get_active_project()
            if not proj:
                raise ValueError("Provide `vcd_path` or open an active project with a simulated `.vcd` waveform.")
            sim_dir = Path(proj.project_dir) / "sim"
            vcds = sorted(sim_dir.glob("*.vcd"), key=lambda p: p.stat().st_mtime, reverse=True)
            if not vcds:
                raise FileNotFoundError(f"No .vcd waveform found in {sim_dir}. Run simulation with $dumpfile first.")
            resolved = vcds[0]

        return inspect_vcd_file(
            resolved,
            signals=signals,
            start_time=start_time,
            end_time=end_time,
            max_transitions=max_transitions,
            render_ascii=render_ascii,
            ascii_width=ascii_width,
        )
