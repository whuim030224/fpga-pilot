"""Configuration and environment discovery for FPGA-Pilot."""

from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


BackendType = Literal["auto", "vivado", "mock"]
VivadoConnectionMode = Literal["auto", "socket", "headless", "batch"]


def discover_vivado_executable(explicit_path: str | None = None) -> str | None:
    """Locate the Vivado executable across PATH and standard Windows/Linux install roots."""
    candidates: list[Path] = []

    if explicit_path:
        p = Path(explicit_path)
        if p.is_dir():
            for name in ("vivado.bat", "vivado"):
                if (p / name).exists():
                    return str((p / name).resolve())
                if (p / "bin" / name).exists():
                    return str((p / "bin" / name).resolve())
        elif p.exists():
            return str(p.resolve())

    env_vivado = os.environ.get("XILINX_VIVADO") or os.environ.get("VIVADO_HOME")
    if env_vivado:
        p = Path(env_vivado)
        for name in ("vivado.bat", "vivado"):
            exe = p / "bin" / name
            if exe.exists():
                return str(exe.resolve())

    for cmd in ("vivado", "vivado.bat"):
        found = shutil.which(cmd)
        if found:
            return str(Path(found).resolve())

    system = platform.system().lower()
    if system == "windows":
        roots = [
            Path(f"{drive}:/{vendor}/Vivado")
            for drive in ("F", "D", "E", "C")
            for vendor in ("Xilinx", "AMD")
        ]
        # Newer Vivado unified installer layouts: <Drive>:\Xilinx\2025.1\Vivado\bin\vivado.bat
        unified_roots = [
            Path(f"{drive}:/{vendor}")
            for drive in ("F", "D", "E", "C")
            for vendor in ("Xilinx", "AMD")
        ]
        for root in roots:
            if root.exists() and root.is_dir():
                versions = sorted(root.iterdir(), reverse=True)
                for ver_dir in versions:
                    exe = ver_dir / "bin" / "vivado.bat"
                    if exe.exists():
                        candidates.append(exe)
        for root in unified_roots:
            if root.exists() and root.is_dir():
                for ver_dir in sorted(root.iterdir(), reverse=True):
                    exe = ver_dir / "Vivado" / "bin" / "vivado.bat"
                    if exe.exists():
                        candidates.append(exe)
    else:
        for base in (Path("/tools/Xilinx/Vivado"), Path("/opt/Xilinx/Vivado"), Path("/opt/AMD/Vivado")):
            if base.exists() and base.is_dir():
                for ver_dir in sorted(base.iterdir(), reverse=True):
                    exe = ver_dir / "bin" / "vivado"
                    if exe.exists():
                        candidates.append(exe)

    if candidates:
        return str(candidates[0].resolve())
    return None


def discover_fast_sim_tools(vivado_exe: str | None = None) -> dict[str, str | None]:
    """Locate optional fast-loop simulation & lint executables, including Vivado's bin dir."""
    vivado_bin = Path(vivado_exe).parent if vivado_exe else None

    def _find(tool: str) -> str | None:
        found = shutil.which(tool)
        if found:
            return found
        if vivado_bin and vivado_bin.exists():
            for ext in (".bat", ""):
                cand = vivado_bin / f"{tool}{ext}"
                if cand.exists():
                    return str(cand.resolve())
        return None

    return {
        "iverilog": shutil.which("iverilog"),
        "vvp": shutil.which("vvp"),
        "verilator": shutil.which("verilator"),
        "yosys": shutil.which("yosys"),
        "xvlog": _find("xvlog"),
        "xelab": _find("xelab"),
        "xsim": _find("xsim"),
    }


def default_package_root() -> Path:
    """Return the repository/package root directory."""
    # src/fpga_pilot/config.py -> repo root is 3 levels up when installed editable or run from source
    here = Path(__file__).resolve()
    repo_candidate = here.parents[2]
    if (repo_candidate / "configs" / "boards").exists():
        return repo_candidate
    return Path.cwd()


class PilotConfig(BaseModel):
    """Runtime settings for FPGA-Pilot MCP Server and Platform API."""

    workspace_root: Path = Field(
        default_factory=lambda: Path(os.environ.get("FPGA_PILOT_WORKSPACE", str(Path.cwd()))).resolve(),
        description="Root workspace directory; all file operations are sandboxed inside this path.",
    )
    backend: BackendType = Field(
        default_factory=lambda: os.environ.get("FPGA_PILOT_BACKEND", "auto"),  # type: ignore[arg-type]
        description="Backend selection: 'auto' (Vivado if available else mock), 'vivado', or 'mock'.",
    )
    vivado_path: str | None = Field(
        default_factory=lambda: os.environ.get("FPGA_PILOT_VIVADO_PATH"),
        description="Explicit path to Vivado executable or installation directory.",
    )
    vivado_mode: VivadoConnectionMode = Field(
        default_factory=lambda: os.environ.get("FPGA_PILOT_VIVADO_MODE", "auto"),  # type: ignore[arg-type]
        description="Vivado bridge mode: 'auto', 'socket', 'headless', or 'batch'.",
    )
    tcl_host: str = Field(
        default_factory=lambda: os.environ.get("FPGA_PILOT_TCL_HOST", "127.0.0.1"),
        description="Host for the Vivado Tcl TCP bridge.",
    )
    tcl_port: int = Field(
        default_factory=lambda: int(os.environ.get("FPGA_PILOT_TCL_PORT", "9999")),
        description="Port for the Vivado Tcl TCP bridge.",
    )
    tcl_timeout_sec: float = Field(
        default_factory=lambda: float(os.environ.get("FPGA_PILOT_TCL_TIMEOUT", "120")),
        description="Default timeout in seconds for synchronous Tcl RPC requests.",
    )
    default_jobs: int = Field(
        default_factory=lambda: int(os.environ.get("FPGA_PILOT_JOBS", "4")),
        description="Default parallel CPU jobs passed to Vivado launch_runs.",
    )
    boards_dir: Path = Field(
        default_factory=lambda: Path(
            os.environ.get("FPGA_PILOT_BOARDS_DIR", str(default_package_root() / "configs" / "boards"))
        ).resolve(),
        description="Directory containing JSON board profile definitions.",
    )
    tcl_bridge_script: Path = Field(
        default_factory=lambda: Path(
            os.environ.get("FPGA_PILOT_TCL_SCRIPT", str(default_package_root() / "tcl" / "vivado_bridge.tcl"))
        ).resolve(),
        description="Path to vivado_bridge.tcl script.",
    )
    allow_unsafe_tcl: bool = Field(
        default_factory=lambda: os.environ.get("FPGA_PILOT_ALLOW_UNSAFE_TCL", "0") == "1",
        description="Allow shell exec / file delete commands in run_vivado_tcl escape hatch.",
    )

    def resolved_vivado_exe(self) -> str | None:
        return discover_vivado_executable(self.vivado_path)
