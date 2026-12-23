"""Fast-loop RTL linter and behavioral simulator adapters (Verilator / iverilog / Vivado xsim)."""

from __future__ import annotations

import re
import shutil
import subprocess
import time
from pathlib import Path

from fpga_pilot.core.parsers import static_lint_hdl
from fpga_pilot.models import LintIssue, LintResult, SimulationResult


def _parse_compiler_diagnostics(output: str, tool_name: str) -> list[LintIssue]:
    issues: list[LintIssue] = []
    # Matches Verilator / iverilog / xvlog style messages
    patterns = [
        # Verilator: %Error: file.sv:12:5: msg   or %Warning-LATCH: file.sv:12:5: msg
        re.compile(r"^%(Error|Warning)(?:-([A-Z0-9_]+))?:\s*([^:]+):(\d+)(?::\d+)?:\s*(.+)$"),
        # iverilog: file.sv:12: syntax error
        re.compile(r"^([^:\r\n]+):(\d+):\s*(error|warning|syntax error)[:\s]*(.*)$", re.IGNORECASE),
        # xvlog: ERROR: [VRFC 10-...] msg [file.sv:12]
        re.compile(r"^(ERROR|WARNING):\s*\[([^\]]+)\]\s*(.+?)\s*\[([^:\]]+):(\d+)\]$"),
    ]
    for raw in output.splitlines():
        line = raw.strip()
        if not line:
            continue
        m0 = patterns[0].match(line)
        if m0:
            sev = "ERROR" if m0.group(1).lower() == "error" else "WARNING"
            issues.append(
                LintIssue(
                    severity=sev,  # type: ignore[arg-type]
                    rule=m0.group(2) or f"{tool_name.upper()}-DIAG",
                    file=Path(m0.group(3)).name,
                    line=int(m0.group(4)),
                    message=m0.group(5).strip(),
                )
            )
            continue
        m2 = patterns[2].match(line)
        if m2:
            issues.append(
                LintIssue(
                    severity=m2.group(1).upper(),  # type: ignore[arg-type]
                    rule=m2.group(2).strip(),
                    file=Path(m2.group(4)).name,
                    line=int(m2.group(5)),
                    message=m2.group(3).strip(),
                )
            )
            continue
        m1 = patterns[1].match(line)
        if m1:
            sev_raw = m1.group(3).lower()
            sev = "WARNING" if "warn" in sev_raw else "ERROR"
            msg = m1.group(4).strip() or m1.group(3)
            issues.append(
                LintIssue(
                    severity=sev,  # type: ignore[arg-type]
                    rule=f"{tool_name.upper()}-SYNTAX",
                    file=Path(m1.group(1)).name,
                    line=int(m1.group(2)),
                    message=msg,
                )
            )
    return issues


def run_fast_lint(
    files: list[Path],
    *,
    top_module: str | None = None,
    vivado_bin_dir: Path | None = None,
) -> LintResult:
    """Run fastest available RTL linter (verilator -> xvlog -> built-in static linter)."""
    builtin_res = static_lint_hdl(files)

    verilator = shutil.which("verilator")
    if verilator:
        cmd = [verilator, "--lint-only", "-Wall"]
        if top_module:
            cmd += ["--top-module", top_module]
        cmd += [str(f) for f in files]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        ext_issues = _parse_compiler_diagnostics(combined, "verilator")
        all_issues = ext_issues + builtin_res.issues
        err_cnt = sum(1 for i in all_issues if i.severity == "ERROR")
        warn_cnt = sum(1 for i in all_issues if i.severity == "WARNING")
        return LintResult(
            passed=(proc.returncode == 0 and err_cnt == 0),
            engine="verilator+builtin",
            files_checked=[f.as_posix() for f in files],
            error_count=err_cnt,
            warning_count=warn_cnt,
            issues=all_issues,
            raw_excerpt=combined.strip()[-2000:],
        )

    xvlog = None
    if vivado_bin_dir:
        for cand in ("xvlog.bat", "xvlog"):
            p = vivado_bin_dir / cand
            if p.exists():
                xvlog = str(p)
                break
    if not xvlog:
        xvlog = shutil.which("xvlog")

    if xvlog:
        cmd = [xvlog, "--sv", "--nolog"] + [str(f) for f in files]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        ext_issues = _parse_compiler_diagnostics(combined, "xvlog")
        all_issues = ext_issues + builtin_res.issues
        err_cnt = sum(1 for i in all_issues if i.severity == "ERROR")
        warn_cnt = sum(1 for i in all_issues if i.severity == "WARNING")
        return LintResult(
            passed=(proc.returncode == 0 and err_cnt == 0),
            engine="xvlog+builtin",
            files_checked=[f.as_posix() for f in files],
            error_count=err_cnt,
            warning_count=warn_cnt,
            issues=all_issues,
            raw_excerpt=combined.strip()[-2000:],
        )

    return builtin_res


def run_iverilog_sim(
    *,
    top_module: str,
    files: list[Path],
    workdir: Path,
) -> SimulationResult | None:
    """Run fast behavioral simulation using Icarus Verilog (`iverilog` + `vvp`) if installed."""
    iverilog = shutil.which("iverilog")
    vvp = shutil.which("vvp")
    if not iverilog or not vvp:
        return None

    start = time.monotonic()
    workdir.mkdir(parents=True, exist_ok=True)
    sim_bin = workdir / f"{top_module}.vvp"

    compile_cmd = [iverilog, "-g2012", "-s", top_module, "-o", str(sim_bin)] + [str(f) for f in files]
    c_proc = subprocess.run(compile_cmd, cwd=str(workdir), capture_output=True, text=True, timeout=60)
    c_out = ((c_proc.stdout or "") + "\n" + (c_proc.stderr or "")).strip()
    if c_proc.returncode != 0:
        return SimulationResult(
            passed=False,
            engine="iverilog",
            top_module=top_module,
            duration_sec=round(time.monotonic() - start, 3),
            error_lines=[ln for ln in c_out.splitlines() if ln.strip()][:20],
            log_excerpt=c_out[-2000:],
        )

    r_proc = subprocess.run([vvp, str(sim_bin)], cwd=str(workdir), capture_output=True, text=True, timeout=120)
    r_out = ((r_proc.stdout or "") + "\n" + (r_proc.stderr or "")).strip()
    return _summarize_sim_output(
        engine="iverilog+vvp",
        top_module=top_module,
        workdir=workdir,
        returncode=r_proc.returncode,
        output=r_out,
        duration_sec=round(time.monotonic() - start, 3),
    )


def run_xsim_standalone(
    *,
    top_module: str,
    files: list[Path],
    workdir: Path,
    vivado_bin_dir: Path | None = None,
) -> SimulationResult | None:
    """Run standalone Vivado xsim (`xvlog` + `xelab` + `xsim -R`) without GUI overhead."""
    def _find(tool: str) -> str | None:
        if vivado_bin_dir:
            for ext in (".bat", ""):
                p = vivado_bin_dir / f"{tool}{ext}"
                if p.exists():
                    return str(p)
        return shutil.which(tool)

    xvlog, xelab, xsim = _find("xvlog"), _find("xelab"), _find("xsim")
    if not (xvlog and xelab and xsim):
        return None

    start = time.monotonic()
    workdir.mkdir(parents=True, exist_ok=True)
    snap = f"{top_module}_sim"

    logs: list[str] = []
    for step, cmd in (
        ("xvlog", [xvlog, "--sv", "--nolog"] + [str(f) for f in files]),
        ("xelab", [xelab, "--nolog", "--debug", "typical", top_module, "-s", snap]),
        ("xsim", [xsim, "--nolog", snap, "-R"]),
    ):
        proc = subprocess.run(cmd, cwd=str(workdir), capture_output=True, text=True, timeout=180)
        out = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        logs.append(f"=== {step} ===\n{out}")
        if proc.returncode != 0:
            joined = "\n".join(logs)
            return SimulationResult(
                passed=False,
                engine="vivado-xsim",
                top_module=top_module,
                duration_sec=round(time.monotonic() - start, 3),
                error_lines=[ln for ln in out.splitlines() if "ERROR" in ln or "FAIL" in ln][:20],
                log_excerpt=joined[-2500:],
            )

    joined = "\n".join(logs)
    return _summarize_sim_output(
        engine="vivado-xsim",
        top_module=top_module,
        workdir=workdir,
        returncode=0,
        output=joined,
        duration_sec=round(time.monotonic() - start, 3),
    )


def _summarize_sim_output(
    *,
    engine: str,
    top_module: str,
    workdir: Path,
    returncode: int,
    output: str,
    duration_sec: float,
) -> SimulationResult:
    vcd_candidates = sorted(workdir.glob("*.vcd"), key=lambda p: p.stat().st_mtime, reverse=True)
    waveform_path = vcd_candidates[0].as_posix() if vcd_candidates else None

    pass_hits = 0
    fail_hits = 0
    error_lines: list[str] = []
    for line in output.splitlines():
        upper = line.upper()
        if any(tok in upper for tok in ("FAIL", "ERROR", "FATAL", "ASSERTION FAILED")):
            fail_hits += 1
            error_lines.append(line.strip())
        elif "PASS" in upper:
            pass_hits += 1

    passed = (returncode == 0) and (fail_hits == 0)
    return SimulationResult(
        passed=passed,
        engine=engine,
        top_module=top_module,
        duration_sec=duration_sec,
        waveform_path=waveform_path,
        assertions_passed=pass_hits,
        assertions_failed=fail_hits,
        error_lines=error_lines[:20],
        log_excerpt=output[-2500:],
    )
