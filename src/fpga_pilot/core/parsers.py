"""High-SNR parsers for Vivado reports/logs and built-in RTL static linter."""

from __future__ import annotations

import re
from collections import OrderedDict
from pathlib import Path

from fpga_pilot.models import (
    DiagnosticMessage,
    LintIssue,
    LintResult,
    LogDrcSummary,
    ResourceMetric,
    TimingPath,
    TimingSummary,
    UtilizationSummary,
)


KNOWN_VIVADO_HINTS: dict[str, str] = {
    "Synth 8-327": "Inferred latch detected. Assign default values to all outputs at the top of the combinational always block and cover all case branches.",
    "Synth 8-6859": "Multi-driven net detected. Ensure each signal is driven by only one always block or continuous assign statement.",
    "Synth 8-3331": "Unconnected port in module instantiation or unused input signal. Verify port bindings.",
    "Synth 8-3332": "Sequential element removed due to constant value. Check reset logic or constant-tied enables.",
    "Timing 38-282": "Design failed timing closure (negative WNS/WHS). Pipeline deep combinational paths or review clock constraints.",
    "NSTD-1": "Unspecified IOSTANDARD on top-level ports. Add IOSTANDARD constraints in XDC before bitstream generation.",
    "UCIO-1": "Unconstrained Logical Port (missing PACKAGE_PIN). Assign physical pins in XDC.",
    "Place 30-574": "Sub-optimal clock placement. Route external clock inputs through a clock-capable (CCIO/MRCC/SRCC) pin or MMCM/PLL.",
    "CDC-1": "Unsafe clock-domain crossing detected. Insert a 2-FF synchronizer (single-bit) or async FIFO (multi-bit bus).",
}


def _hint_for_code(code: str, msg: str) -> str:
    for key, hint in KNOWN_VIVADO_HINTS.items():
        if key.lower() in code.lower() or key.lower() in msg.lower():
            return hint
    if "latch" in msg.lower():
        return KNOWN_VIVADO_HINTS["Synth 8-327"]
    if "multi-driven" in msg.lower() or "multiple drivers" in msg.lower():
        return KNOWN_VIVADO_HINTS["Synth 8-6859"]
    return ""


def _parse_optional_float(token: str) -> float | None:
    token = token.strip()
    if token in ("", "NA", "N/A", "-"):
        return None
    try:
        return float(token)
    except ValueError:
        return None


def _parse_optional_int(token: str) -> int:
    token = token.strip()
    if token in ("", "NA", "N/A", "-"):
        return 0
    try:
        return int(float(token))
    except ValueError:
        return 0


def parse_timing_summary(
    text: str,
    report_path: str | None = None,
    max_paths: int = 5,
) -> TimingSummary:
    """Parse Vivado `report_timing_summary` text into a structured TimingSummary."""
    wns = tns = whs = ths = wpws = None
    failing_setup = total_setup = failing_hold = 0

    lines = text.splitlines()
    for idx, line in enumerate(lines):
        if "WNS(ns)" in line and "TNS(ns)" in line and "WHS(ns)" in line:
            # Skip separator dashed line(s) and grab the numeric summary row
            for lookahead in range(idx + 1, min(idx + 6, len(lines))):
                row = lines[lookahead].strip()
                if not row or set(row) <= set("- "):
                    continue
                cols = row.split()
                if len(cols) >= 8:
                    wns = _parse_optional_float(cols[0])
                    tns = _parse_optional_float(cols[1])
                    failing_setup = _parse_optional_int(cols[2])
                    total_setup = _parse_optional_int(cols[3])
                    whs = _parse_optional_float(cols[4])
                    ths = _parse_optional_float(cols[5])
                    failing_hold = _parse_optional_int(cols[6])
                    if len(cols) >= 9:
                        wpws = _parse_optional_float(cols[8])
                    break
            break

    # Extract detailed paths from Max/Min Delay Paths sections
    paths: list[TimingPath] = []
    block_pattern = re.compile(
        r"Slack\s*\((?:MET|VIOLATED)\)\s*:\s*([-+]?[0-9]+(?:\.[0-9]+)?)ns"
        r".*?Source:\s*([^\r\n]+)"
        r".*?Destination:\s*([^\r\n]+)",
        re.DOTALL,
    )
    for match in block_pattern.finditer(text):
        start = match.start()
        snippet = text[start : start + 900]
        slack = float(match.group(1))
        source = match.group(2).strip()
        dest = match.group(3).strip()

        pg = re.search(r"Path Group:\s*([^\r\n]+)", snippet)
        req = re.search(r"Requirement:\s*([-+]?[0-9]+(?:\.[0-9]+)?)ns", snippet)
        dpd = re.search(r"Data Path Delay:\s*([-+]?[0-9]+(?:\.[0-9]+)?)ns", snippet)
        lvl = re.search(r"Logic Levels:\s*(\d+)", snippet)

        logic_levels = int(lvl.group(1)) if lvl else None
        hint = ""
        if slack < 0:
            if logic_levels is not None and logic_levels >= 8:
                hint = f"High logic depth ({logic_levels} levels). Insert a pipeline register along this combinational cone."
            else:
                hint = "Negative slack path. Inspect fanout, routing congestion, or register retiming."

        paths.append(
            TimingPath(
                slack_ns=slack,
                source=source,
                destination=dest,
                path_group=pg.group(1).strip() if pg else "",
                requirement_ns=float(req.group(1)) if req else None,
                data_path_delay_ns=float(dpd.group(1)) if dpd else None,
                logic_levels=logic_levels,
                hint=hint,
            )
        )

    # Sort worst slack first
    paths.sort(key=lambda p: p.slack_ns)
    paths = paths[:max_paths]

    timing_met = True
    if wns is not None and wns < 0:
        timing_met = False
    if whs is not None and whs < 0:
        timing_met = False
    if failing_setup > 0 or failing_hold > 0:
        timing_met = False
    if "Timing constraints are not met" in text:
        timing_met = False

    recommendations: list[str] = []
    if not timing_met:
        if wns is not None and wns < 0:
            recommendations.append(
                f"Setup timing violation detected (WNS={wns:.3f}ns, {failing_setup} failing endpoints). "
                "Focus on the worst critical path first: pipeline high logic-level arithmetic/mux trees or enable retiming."
            )
        if whs is not None and whs < 0:
            recommendations.append(
                f"Hold timing violation detected (WHS={whs:.3f}ns). Verify clock buffers (BUFG), generated clocks, and false-path/CDC constraints."
            )
    elif wns is None:
        recommendations.append(
            "No WNS timing table found. Ensure a valid `create_clock` constraint exists in your XDC file."
        )
    else:
        recommendations.append(f"All user timing constraints met (WNS={wns:.3f}ns, WHS={whs if whs is not None else 0.0:.3f}ns).")

    return TimingSummary(
        report_path=report_path,
        timing_met=timing_met,
        wns_ns=wns,
        tns_ns=tns,
        whs_ns=whs,
        ths_ns=ths,
        wpws_ns=wpws,
        failing_setup_endpoints=failing_setup,
        total_setup_endpoints=total_setup,
        failing_hold_endpoints=failing_hold,
        critical_paths=paths,
        recommendations=recommendations,
    )


_UTIL_TARGETS = (
    ("Slice LUTs", "LUT"),
    ("CLB LUTs", "LUT"),
    ("LUT as Memory", "LUTRAM"),
    ("Slice Registers", "FF"),
    ("CLB Registers", "FF"),
    ("Block RAM Tile", "BRAM"),
    ("URAM", "URAM"),
    ("DSPs", "DSP"),
    ("Bonded IOB", "IO"),
    ("BUFGCTRL", "BUFG"),
    ("BUFGCE", "BUFG"),
)


def parse_utilization_report(
    text: str,
    report_path: str | None = None,
) -> UtilizationSummary:
    """Parse Vivado `report_utilization` markdown tables into structured resource metrics."""
    seen: OrderedDict[str, ResourceMetric] = OrderedDict()

    for line in text.splitlines():
        if "|" not in line:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 5:
            continue
        raw_name = cells[0].rstrip("*").strip()
        canonical = None
        for prefix, label in _UTIL_TARGETS:
            if raw_name.lower() == prefix.lower():
                canonical = label
                break
        if canonical is None or canonical in seen:
            continue

        try:
            used = int(float(cells[1]))
            # Vivado 7-series/UltraScale tables have columns:
            # Site Type | Used | Fixed | Prohibited | Available | Util%
            # or Site Type | Used | Fixed | Available | Util%
            pct_str = cells[-1].lstrip("<").strip()
            avail_str = cells[-2].strip()
            available = int(float(avail_str))
            util_pct = float(pct_str)
        except ValueError:
            continue

        seen[canonical] = ResourceMetric(
            resource=canonical,
            used=used,
            available=available,
            util_pct=util_pct,
        )

    warnings: list[str] = []
    for metric in seen.values():
        if metric.util_pct >= 80.0:
            warnings.append(
                f"High {metric.resource} utilization ({metric.util_pct:.1f}%: {metric.used}/{metric.available}) may cause routing congestion and timing degradation."
            )

    return UtilizationSummary(
        report_path=report_path,
        metrics=list(seen.values()),
        warnings=warnings,
    )


_RE_VIVADO_MSG = re.compile(
    r"^(ERROR|CRITICAL WARNING|WARNING):\s*\[([^\]]+)\]\s*(.+)$"
)
_RE_DRC_LINE = re.compile(
    r"^\|\s*([A-Z0-9_-]+)\s*\|\s*(Error|Critical Warning|Warning|Advisory)\s*\|\s*([^|]+)\|\s*(\d+)\s*\|$",
    re.IGNORECASE,
)


def parse_vivado_log_and_drc(
    texts: list[tuple[str, str]],
    max_warnings: int = 15,
) -> LogDrcSummary:
    """Compress and deduplicate Vivado log and DRC reports into high-SNR diagnostics."""
    errors: OrderedDict[tuple[str, str], DiagnosticMessage] = OrderedDict()
    crit_warnings: OrderedDict[tuple[str, str], DiagnosticMessage] = OrderedDict()
    warnings: OrderedDict[tuple[str, str], DiagnosticMessage] = OrderedDict()

    err_total = crit_total = warn_total = drc_errors = drc_warnings = 0
    sources: list[str] = []

    for source_name, content in texts:
        sources.append(source_name)
        for raw_line in content.splitlines():
            line = raw_line.strip()
            if not line:
                continue

            m = _RE_VIVADO_MSG.match(line)
            if m:
                sev, code, msg = m.group(1), m.group(2).strip(), m.group(3).strip()
                norm_key = (code, re.sub(r"\b\d+\b", "<N>", msg)[:120])
                if sev == "ERROR":
                    err_total += 1
                    bucket = errors
                elif sev == "CRITICAL WARNING":
                    crit_total += 1
                    bucket = crit_warnings
                else:
                    warn_total += 1
                    bucket = warnings

                if norm_key in bucket:
                    bucket[norm_key].count += 1
                else:
                    bucket[norm_key] = DiagnosticMessage(
                        severity=sev,  # type: ignore[arg-type]
                        code=code,
                        count=1,
                        message=msg,
                        suggestion=_hint_for_code(code, msg),
                    )
                continue

            drc_m = _RE_DRC_LINE.match(line)
            if drc_m:
                rule_id = drc_m.group(1).strip()
                drc_sev = drc_m.group(2).strip().lower()
                desc = drc_m.group(3).strip()
                cnt = int(drc_m.group(4))
                if drc_sev == "error":
                    drc_errors += cnt
                    err_total += cnt
                    key = (rule_id, desc)
                    errors[key] = DiagnosticMessage(
                        severity="ERROR",
                        code=rule_id,
                        count=cnt,
                        message=desc,
                        suggestion=_hint_for_code(rule_id, desc),
                    )
                elif drc_sev in ("critical warning", "warning"):
                    drc_warnings += cnt
                    warn_total += cnt
                    key = (rule_id, desc)
                    target = crit_warnings if "critical" in drc_sev else warnings
                    target[key] = DiagnosticMessage(
                        severity="CRITICAL WARNING" if "critical" in drc_sev else "WARNING",
                        code=rule_id,
                        count=cnt,
                        message=desc,
                        suggestion=_hint_for_code(rule_id, desc),
                    )

    top_warn_list = sorted(warnings.values(), key=lambda d: d.count, reverse=True)[:max_warnings]

    return LogDrcSummary(
        sources=sources,
        error_count=err_total,
        critical_warning_count=crit_total,
        warning_count=warn_total,
        drc_errors=drc_errors,
        drc_warnings=drc_warnings,
        errors=list(errors.values()),
        critical_warnings=list(crit_warnings.values()),
        top_warnings=top_warn_list,
    )


def static_lint_hdl(file_paths: list[Path], *, treat_as_testbench: bool = False) -> LintResult:
    """Lightweight, zero-dependency static Verilog/SystemVerilog RTL linter.

    Catches high-frequency AI-generated HDL pitfalls before launching heavy EDA tools.
    """
    issues: list[LintIssue] = []
    checked: list[str] = []

    for path in file_paths:
        checked.append(path.as_posix())
        text = path.read_text(encoding="utf-8", errors="replace")
        # Strip block comments while preserving newlines
        clean = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.DOTALL)
        lines = clean.splitlines()

        module_count = 0
        endmodule_count = 0
        begin_depth = 0
        in_seq_block = False
        in_comb_block = False
        block_entry_depth = 0
        in_case_in_comb = False
        saw_default_in_case = False
        case_start_line = 0

        is_tb = treat_as_testbench or path.name.lower().startswith("tb_") or "_tb." in path.name.lower()

        for lineno, raw_line in enumerate(lines, start=1):
            code = re.sub(r"//.*$", "", raw_line).strip()
            if not code:
                continue

            module_count += len(re.findall(r"\bmodule\b", code))
            endmodule_count += len(re.findall(r"\bendmodule\b", code))

            # Detect block entry
            if re.search(r"\balways_ff\b|\balways\s*@\s*\([^)]*\b(posedge|negedge)\b", code):
                in_seq_block = True
                in_comb_block = False
                block_entry_depth = begin_depth
            elif re.search(r"\balways_comb\b|\balways\s*@\s*\(\s*\*\s*\)", code):
                in_comb_block = True
                in_seq_block = False
                block_entry_depth = begin_depth

            # Track begin / end
            begins = len(re.findall(r"\bbegin\b", code))
            ends = len(re.findall(r"\bend\b", code))
            begin_depth += begins - ends

            if not is_tb:
                # Rule 1: Delay statements in synthesizable RTL
                if re.search(r"(^|[\s;])#\d+", code) and not re.search(r"#\s*\(", code):
                    issues.append(
                        LintIssue(
                            severity="WARNING",
                            rule="RTL-DELAY-IN-SYNTH",
                            file=path.name,
                            line=lineno,
                            message="Delay control (#N) found in synthesizable RTL file.",
                            suggestion="Remove #N delays from RTL; delays are ignored by synthesis and belong in testbenches.",
                        )
                    )

                # Rule 2: Blocking assignment '=' inside sequential always_ff / posedge block
                if in_seq_block and not re.search(r"\b(for|localparam|parameter|int|integer|genvar)\b", code):
                    if re.search(r"(?<![=!<>])=(?![=])", code) and "<=" not in code:
                        issues.append(
                            LintIssue(
                                severity="WARNING",
                                rule="RTL-BLOCKING-IN-SEQ",
                                file=path.name,
                                line=lineno,
                                message=f"Blocking assignment '=' inside sequential block: `{code}`",
                                suggestion="Use non-blocking assignment '<=' for flip-flop registers in always_ff / posedge blocks.",
                            )
                        )

                # Rule 3: Non-blocking assignment '<=' inside combinational block
                if in_comb_block and "<=" in code and not re.search(r"\b(if|else\s+if|while)\s*\(", code):
                    issues.append(
                        LintIssue(
                            severity="ERROR",
                            rule="RTL-NONBLOCKING-IN-COMB",
                            file=path.name,
                            line=lineno,
                            message=f"Non-blocking assignment '<=' inside combinational block: `{code}`",
                            suggestion="Use blocking assignment '=' inside always_comb / always @(*) blocks.",
                        )
                    )

                # Rule 4: Combinational case without default branch -> latch hazard
                if in_comb_block and re.search(r"\b(case|casez|casex)\s*\(", code):
                    in_case_in_comb = True
                    saw_default_in_case = False
                    case_start_line = lineno
                if in_case_in_comb and re.search(r"\bdefault\s*:", code):
                    saw_default_in_case = True
                if in_case_in_comb and re.search(r"\bendcase\b", code):
                    if not saw_default_in_case:
                        issues.append(
                            LintIssue(
                                severity="WARNING",
                                rule="RTL-CASE-NO-DEFAULT",
                                file=path.name,
                                line=case_start_line,
                                message="Combinational case statement lacks a `default:` branch (latch risk).",
                                suggestion="Add a `default:` branch assigning safe default values to all outputs.",
                            )
                        )
                    in_case_in_comb = False

            if (in_seq_block or in_comb_block) and ends > 0 and begin_depth <= block_entry_depth:
                in_seq_block = False
                in_comb_block = False

        if module_count != endmodule_count:
            issues.append(
                LintIssue(
                    severity="ERROR",
                    rule="RTL-UNMATCHED-MODULE",
                    file=path.name,
                    message=f"Mismatched module/endmodule count ({module_count} module vs {endmodule_count} endmodule).",
                    suggestion="Ensure every `module` declaration has a matching `endmodule`.",
                )
            )
        if begin_depth != 0:
            issues.append(
                LintIssue(
                    severity="ERROR",
                    rule="RTL-UNMATCHED-BEGIN-END",
                    file=path.name,
                    message=f"Unbalanced begin/end blocks (net depth = {begin_depth}).",
                    suggestion="Check every `begin` has a matching `end`.",
                )
            )

    err_cnt = sum(1 for i in issues if i.severity == "ERROR")
    warn_cnt = sum(1 for i in issues if i.severity == "WARNING")
    return LintResult(
        passed=err_cnt == 0,
        engine="builtin-rtl-linter",
        files_checked=checked,
        error_count=err_cnt,
        warning_count=warn_cnt,
        issues=issues,
    )
