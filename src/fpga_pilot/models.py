"""Typed domain models shared across backends, MCP tools, and HTTP APIs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class EnvironmentStatus(BaseModel):
    version: str
    active_backend: str
    configured_backend: str
    workspace_root: str
    vivado_executable: str | None = None
    vivado_version: str | None = None
    vivado_bridge_connected: bool = False
    tcl_endpoint: str
    fast_sim_tools: dict[str, str | None] = Field(default_factory=dict)
    boards_loaded: int = 0
    active_project: str | None = None
    notes: list[str] = Field(default_factory=list)


class PinDefinition(BaseModel):
    pin: str
    bank: int
    iostandard: str
    vcco_v: float
    direction: Literal["in", "out", "inout", "clk", "reset"] = "inout"
    signal_hint: str = ""
    freq_mhz: float | None = None


class BoardProfile(BaseModel):
    board_id: str
    name: str
    vendor: str = "AMD/Xilinx"
    family: str
    part: str
    clock_mhz: float
    clock_pin: str
    clock_iostandard: str = "LVCMOS33"
    banks_vcco: dict[str, float] = Field(default_factory=dict)
    pins: dict[str, PinDefinition] = Field(default_factory=dict)
    notes: str = ""


class ProjectInfo(BaseModel):
    name: str
    project_dir: str
    xpr_path: str
    part: str
    board_id: str | None = None
    top_module: str | None = None
    sim_top: str | None = None
    sources: list[str] = Field(default_factory=list)
    sim_sources: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    runs: dict[str, str] = Field(default_factory=dict)
    backend: str = "vivado"


class LintIssue(BaseModel):
    severity: Literal["ERROR", "WARNING", "INFO"]
    rule: str
    file: str
    line: int | None = None
    message: str
    suggestion: str = ""


class LintResult(BaseModel):
    passed: bool
    engine: str
    files_checked: list[str]
    error_count: int = 0
    warning_count: int = 0
    issues: list[LintIssue] = Field(default_factory=list)
    raw_excerpt: str = ""


class SimulationResult(BaseModel):
    passed: bool
    engine: str
    top_module: str
    duration_sec: float = 0.0
    waveform_path: str | None = None
    assertions_passed: int = 0
    assertions_failed: int = 0
    error_lines: list[str] = Field(default_factory=list)
    log_excerpt: str = ""


class XdcValidationIssue(BaseModel):
    severity: Literal["ERROR", "WARNING"]
    code: str
    line: int | None = None
    pin: str | None = None
    port: str | None = None
    message: str
    suggestion: str = ""


class XdcValidationResult(BaseModel):
    valid: bool
    xdc_path: str
    board_id: str | None = None
    ports_checked: int = 0
    clocks_defined: list[str] = Field(default_factory=list)
    error_count: int = 0
    warning_count: int = 0
    issues: list[XdcValidationIssue] = Field(default_factory=list)


class TimingPath(BaseModel):
    slack_ns: float
    source: str
    destination: str
    path_group: str = ""
    requirement_ns: float | None = None
    data_path_delay_ns: float | None = None
    logic_levels: int | None = None
    hint: str = ""


class TimingSummary(BaseModel):
    report_path: str | None = None
    timing_met: bool
    wns_ns: float | None = None
    tns_ns: float | None = None
    whs_ns: float | None = None
    ths_ns: float | None = None
    wpws_ns: float | None = None
    failing_setup_endpoints: int = 0
    total_setup_endpoints: int = 0
    failing_hold_endpoints: int = 0
    critical_paths: list[TimingPath] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)


class ResourceMetric(BaseModel):
    resource: str
    used: int
    available: int
    util_pct: float


class UtilizationSummary(BaseModel):
    report_path: str | None = None
    metrics: list[ResourceMetric] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class DiagnosticMessage(BaseModel):
    severity: Literal["ERROR", "CRITICAL WARNING", "WARNING"]
    code: str = ""
    count: int = 1
    message: str
    suggestion: str = ""


class LogDrcSummary(BaseModel):
    sources: list[str] = Field(default_factory=list)
    error_count: int = 0
    critical_warning_count: int = 0
    warning_count: int = 0
    drc_errors: int = 0
    drc_warnings: int = 0
    errors: list[DiagnosticMessage] = Field(default_factory=list)
    critical_warnings: list[DiagnosticMessage] = Field(default_factory=list)
    top_warnings: list[DiagnosticMessage] = Field(default_factory=list)


class HardwareTarget(BaseModel):
    target_name: str
    device_name: str
    part: str
    status: str = "connected"


class ProgramResult(BaseModel):
    action: Literal["scan", "program"]
    success: bool
    targets: list[HardwareTarget] = Field(default_factory=list)
    bitstream_path: str | None = None
    message: str = ""


class JobRecord(BaseModel):
    job_id: str
    kind: str
    project_name: str | None = None
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"] = "queued"
    progress_pct: int = 0
    stage: str = "queued"
    created_at: str = Field(default_factory=utc_now_iso)
    started_at: str | None = None
    finished_at: str | None = None
    elapsed_sec: float = 0.0
    log_tail: list[str] = Field(default_factory=list)
    result: dict[str, Any] | None = None
    error: str | None = None


class WaveformTransition(BaseModel):
    time: int
    value: str


class WaveformSignalSummary(BaseModel):
    name: str
    short_name: str
    width: int = 1
    initial_value: str = "x"
    final_value: str = "x"
    transition_count: int = 0
    transitions: list[WaveformTransition] = Field(default_factory=list)


class WaveformInspectionResult(BaseModel):
    vcd_path: str
    timescale: str = "1ns"
    total_duration: int = 0
    window_start: int = 0
    window_end: int = 0
    total_signals_in_file: int = 0
    available_signals: list[str] = Field(default_factory=list)
    signals: list[WaveformSignalSummary] = Field(default_factory=list)
    ascii_diagram: str = ""


class TclExecutionResult(BaseModel):
    success: bool
    command: str
    output: str = ""
    error: str | None = None
    elapsed_sec: float = 0.0
    mode: str = "socket"
