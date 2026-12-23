"""Vendor-neutral abstract interface for FPGA EDA backends."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from fpga_pilot.core.jobs import JobContext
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


class FpgaBackend(ABC):
    """Abstract base class enabling Vivado, Quartus, Gowin, and Mock backends."""

    name: str = "base"

    @abstractmethod
    def is_connected(self) -> bool:
        """Return True if persistent EDA bridge is connected."""

    @abstractmethod
    def get_tool_version(self) -> str | None:
        """Return installed/connected EDA tool version if known."""

    @abstractmethod
    def connect(self, *, mode: str = "auto", host: str | None = None, port: int | None = None) -> dict[str, Any]:
        """Connect to an existing EDA bridge or launch a persistent headless session."""

    @abstractmethod
    def create_project(
        self,
        *,
        name: str,
        project_dir: Path,
        part: str,
        board_id: str | None = None,
        force: bool = True,
    ) -> ProjectInfo:
        """Create a new FPGA project directory and native project file."""

    @abstractmethod
    def open_project(self, xpr_path: Path) -> ProjectInfo:
        """Open an existing FPGA project."""

    @abstractmethod
    def get_active_project(self) -> ProjectInfo | None:
        """Return the currently loaded project metadata, if any."""

    @abstractmethod
    def add_files(
        self,
        *,
        sources: list[Path] | None = None,
        sim_sources: list[Path] | None = None,
        constraints: list[Path] | None = None,
        top_module: str | None = None,
        sim_top: str | None = None,
    ) -> ProjectInfo:
        """Register RTL, simulation, or constraint files and optional top modules."""

    @abstractmethod
    def lint_rtl(self, files: list[Path], *, top_module: str | None = None) -> LintResult:
        """Run fast RTL lint checks."""

    @abstractmethod
    def run_simulation(
        self,
        *,
        top_module: str,
        files: list[Path],
        runtime: str = "all",
        job_ctx: JobContext | None = None,
    ) -> SimulationResult:
        """Run behavioral HDL simulation."""

    @abstractmethod
    def run_synthesis(
        self,
        *,
        jobs: int = 4,
        job_ctx: JobContext | None = None,
    ) -> dict[str, Any]:
        """Execute synthesis and export structured timing/utilization/DRC reports."""

    @abstractmethod
    def run_implementation(
        self,
        *,
        jobs: int = 4,
        generate_bitstream: bool = True,
        job_ctx: JobContext | None = None,
    ) -> dict[str, Any]:
        """Execute placement, routing, and optional bitstream generation."""

    @abstractmethod
    def get_timing_report(self, *, stage: str = "auto", max_paths: int = 5) -> TimingSummary:
        """Return parsed timing summary for synthesized or implemented design."""

    @abstractmethod
    def get_utilization_report(self, *, stage: str = "auto") -> UtilizationSummary:
        """Return parsed resource utilization summary."""

    @abstractmethod
    def get_drc_and_log_summary(self, *, max_warnings: int = 15) -> LogDrcSummary:
        """Return deduplicated error/warning/DRC summary from recent runs."""

    @abstractmethod
    def scan_hardware_targets(self) -> list[HardwareTarget]:
        """Discover connected JTAG/FPGA hardware devices."""

    @abstractmethod
    def program_fpga(self, *, bitstream_path: Path, target_name: str | None = None) -> ProgramResult:
        """Program the connected FPGA hardware target with a bitstream."""

    @abstractmethod
    def run_tcl(self, command: str) -> TclExecutionResult:
        """Execute a Tcl command against the backend session."""
